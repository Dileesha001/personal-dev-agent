"""Exact-template EC2 lifecycle boundary for disposable Docker controllers.

The caller supplies a trusted durable journal and SDK clients. Generated code
never receives these objects or their credentials. Uncertain launches are not
retried: reconciliation is a separate read-only operation.
"""
import hashlib
import json
import re


class CloudWorkerError(ValueError):
    pass


class Ec2Lifecycle:
    def __init__(self, ec2, sts, journal, *, template_id, version, stack_id, admission=None, reader=None):
        if (not re.fullmatch(r"lt-[a-f0-9]{8,32}", template_id)
                or not re.fullmatch(r"[1-9][0-9]{0,5}", version)
                or not re.fullmatch(r"arn:aws:cloudformation:ap-southeast-2:145305170734:stack/[A-Za-z0-9-]+/[A-Za-z0-9-]+", stack_id)):
            raise CloudWorkerError("invalid_worker_scope")
        self.ec2, self.sts, self.journal = ec2, sts, journal
        self.template_id, self.version, self.stack_id = template_id, version, stack_id
        self.admission = admission
        self.reader = ec2 if reader is None else reader

    def binding(self, payload_sha256):
        return hashlib.sha256(json.dumps([self.template_id, self.version, self.stack_id,
            payload_sha256], separators=(",", ":")).encode()).hexdigest()

    def _identity(self):
        if self.sts.get_caller_identity().get("Account") != "145305170734":
            raise CloudWorkerError("worker_account_mismatch")

    def _job(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise CloudWorkerError("invalid_worker_job")
        return self.journal.read(job_id)

    def launch(self, job_id, payload_sha256):
        self._identity()
        if self.admission is None or self.admission() is not True:
            raise CloudWorkerError("worker_admission_denied")
        if not isinstance(payload_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", payload_sha256):
            raise CloudWorkerError("invalid_worker_payload")
        saved = self._job(job_id)
        binding = self.binding(payload_sha256)
        if saved["binding"] != binding:
            raise CloudWorkerError("worker_plan_changed")
        if saved["state"] != "prepared":
            raise CloudWorkerError("worker_dispatch_already_claimed")
        # Must durably commit before any EC2 mutation. Failure leaves no launch.
        self.journal.claim(job_id, binding)
        self._identity()
        if self.admission() is not True:
            raise CloudWorkerError("worker_admission_denied")
        result = self.ec2.run_instances(LaunchTemplate={"LaunchTemplateId": self.template_id,
            "Version": self.version}, MinCount=1, MaxCount=1, ClientToken=job_id,
            TagSpecifications=[{"ResourceType": "instance", "Tags": [
                {"Key": "AgentStackId", "Value": self.stack_id},
                {"Key": "AgentJobId", "Value": job_id},
                {"Key": "AgentPayloadSha256", "Value": payload_sha256}]},
                *[{"ResourceType": kind, "Tags": [
                    {"Key": "AgentStackId", "Value": self.stack_id},
                    {"Key": "AgentJobId", "Value": job_id}]} for kind in ("volume", "network-interface")]])
        instances = result.get("Instances", [])
        if len(instances) != 1 or not re.fullmatch(r"i-[a-f0-9]{8,32}", instances[0].get("InstanceId", "")):
            raise CloudWorkerError("worker_launch_uncertain")
        instance_id = instances[0]["InstanceId"]
        self.journal.launched(job_id, instance_id)
        if self.admission() is not True:
            self.cancel(job_id)
            raise CloudWorkerError("worker_admission_revoked_after_launch")
        return instance_id

    def reconcile(self, job_id):
        self._identity()
        saved = self._job(job_id)
        if saved.get("instance_id"):
            return self.inspect(job_id)["InstanceId"]
        if saved["state"] != "dispatching":
            raise CloudWorkerError("worker_reconciliation_unavailable")
        response = self.reader.describe_instances(Filters=[
            {"Name": "tag:AgentJobId", "Values": [job_id]},
            {"Name": "tag:AgentStackId", "Values": [self.stack_id]},
            {"Name": "client-token", "Values": [job_id]}], MaxResults=5)
        found = [instance for reservation in response.get("Reservations", [])
                 for instance in reservation.get("Instances", [])]
        if len(found) != 1 or response.get("NextToken"):
            raise CloudWorkerError("worker_launch_uncertain")
        instance = found[0]
        tags = {tag["Key"]: tag["Value"] for tag in instance.get("Tags", [])}
        if (tags.get("aws:ec2launchtemplate:id") != self.template_id
                or tags.get("aws:ec2launchtemplate:version") != self.version
                or tags.get("AgentJobId") != job_id or tags.get("AgentStackId") != self.stack_id
                or tags.get("AgentPayloadSha256") != saved["payload_sha256"]):
            raise CloudWorkerError("worker_ownership_mismatch")
        self.journal.launched(job_id, instance["InstanceId"])
        return instance["InstanceId"]

    def inspect(self, job_id):
        self._identity()
        saved = self._job(job_id)
        instance_id = saved.get("instance_id")
        if not isinstance(instance_id, str) or not re.fullmatch(r"i-[a-f0-9]{8,32}", instance_id):
            raise CloudWorkerError("worker_identity_unconfirmed")
        result = self.reader.describe_instances(InstanceIds=[instance_id])
        instances = [instance for reservation in result.get("Reservations", [])
                     for instance in reservation.get("Instances", [])]
        if len(instances) != 1:
            raise CloudWorkerError("worker_identity_unconfirmed")
        instance = instances[0]
        tags = {tag["Key"]: tag["Value"] for tag in instance.get("Tags", [])}
        if (instance.get("InstanceId") != instance_id or tags.get("AgentJobId") != job_id
                or instance.get("ClientToken") != job_id
                or tags.get("AgentStackId") != self.stack_id
                or tags.get("AgentPayloadSha256") != saved.get("payload_sha256")
                or tags.get("aws:ec2launchtemplate:id") != self.template_id
                or tags.get("aws:ec2launchtemplate:version") != self.version):
            raise CloudWorkerError("worker_ownership_mismatch")
        return instance

    def cancel(self, job_id):
        instance = self.inspect(job_id)
        self.journal.cancel_requested(job_id)
        if instance["State"]["Name"] != "terminated":
            self.ec2.terminate_instances(InstanceIds=[instance["InstanceId"]])
        # Request acceptance is not cleanup confirmation.
        observed = self.inspect(job_id)
        return {"instance_id": instance["InstanceId"],
                "termination_confirmed": observed["State"]["Name"] == "terminated"}
