"""Conditional DynamoDB lifecycle records; no automatic dispatch replay."""
import re

from .cloud import CloudWorkerError


class DynamoWorkerJournal:
    def __init__(self, table, *, owner):
        if not isinstance(owner, str) or not 1 <= len(owner) <= 128:
            raise CloudWorkerError("invalid_worker_owner")
        self.table, self.owner = table, owner

    def _key(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise CloudWorkerError("invalid_worker_job")
        return {"pk": "owner#" + self.owner, "sk": "cloud-worker#" + job_id}

    def read(self, job_id):
        item = self.table.get_item(Key=self._key(job_id), ConsistentRead=True).get("Item")
        if item is None:
            raise CloudWorkerError("worker_record_unavailable")
        return item

    def _put(self, item, previous=None):
        arguments = {"Item": item}
        if previous is None:
            arguments["ConditionExpression"] = "attribute_not_exists(pk)"
        else:
            arguments.update(ConditionExpression="#v = :expected",
                ExpressionAttributeNames={"#v": "version"},
                ExpressionAttributeValues={":expected": previous["version"]})
        try:
            self.table.put_item(**arguments)
        except self.table.meta.client.exceptions.ConditionalCheckFailedException:
            raise CloudWorkerError("worker_record_changed") from None

    def prepare(self, job_id, *, binding, payload_sha256):
        if any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value)
               for value in (binding, payload_sha256)):
            raise CloudWorkerError("invalid_worker_plan")
        self._put({**self._key(job_id), "version": 1, "binding": binding,
            "payload_sha256": payload_sha256, "state": "prepared"})

    def claim(self, job_id, binding):
        previous = self.read(job_id)
        if previous["state"] != "prepared" or previous["binding"] != binding:
            raise CloudWorkerError("worker_dispatch_already_claimed")
        self._put({**previous, "version": previous["version"] + 1, "state": "dispatching"}, previous)

    def launched(self, job_id, instance_id):
        previous = self.read(job_id)
        if (previous["state"] != "dispatching" or previous.get("instance_id") is not None
                or not isinstance(instance_id, str) or not re.fullmatch(r"i-[a-f0-9]{8,32}", instance_id)):
            raise CloudWorkerError("worker_launch_uncertain")
        self._put({**previous, "version": previous["version"] + 1,
                   "state": "running", "instance_id": instance_id}, previous)

    def cancel_requested(self, job_id):
        previous = self.read(job_id)
        if previous["state"] in {"completed", "cancelled", "failed"}:
            return
        self._put({**previous, "version": previous["version"] + 1,
                   "cancellation_requested": True}, previous)

    def finish(self, job_id, *, instance_id, status, receipt_sha256, cleanup_confirmed):
        if (status not in {"completed", "cancelled", "failed"} or cleanup_confirmed is not True
                or not isinstance(receipt_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", receipt_sha256)):
            raise CloudWorkerError("invalid_worker_completion")
        previous = self.read(job_id)
        if previous.get("instance_id") != instance_id or previous["state"] not in {
                "running", "completed", "cancelled", "failed"}:
            raise CloudWorkerError("worker_completion_identity_mismatch")
        if previous["state"] != "running":
            if previous["state"] != status or previous.get("receipt_sha256") != receipt_sha256:
                raise CloudWorkerError("worker_completion_changed")
            return
        self._put({**previous, "version": previous["version"] + 1, "state": status,
            "receipt_sha256": receipt_sha256, "cleanup_confirmed": True}, previous)
