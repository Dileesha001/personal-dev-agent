"""Private S3 artifacts and exact-template lifecycle adapter for T43.

Clients and lifecycle must be supplied by the scoped runtime factory, with one
SDK attempt and pinned identity/endpoints. This module never uses setup keys.
"""
import hashlib
import json
import re

from personal_dev_agent.live.limits import LimitError
from .cloud import Ec2Lifecycle, CloudWorkerError
from .hosted_development import encoded, digest, validate_manifest


ACCOUNT = '145305170734'


class DevelopmentArtifacts:
    def __init__(self, s3, *, bucket):
        if type(bucket) is not str or not re.fullmatch('personal-dev-agent-[a-z0-9-]{3,100}', bucket):
            raise LimitError('development_artifact_bucket_denied')
        self.s3, self.bucket = s3, bucket

    def put(self, raw, *, sha256):
        if type(raw) is not bytes or len(raw) > 1_048_576 or hashlib.sha256(raw).hexdigest() != sha256:
            raise LimitError('development_artifact_drift')
        key = 'development/' + sha256 + '.json'
        result = self.s3.put_object(Bucket=self.bucket, Key=key, Body=raw,
            ExpectedBucketOwner=ACCOUNT, ServerSideEncryption='AES256', ContentType='application/json',
            Metadata={'sha256': sha256})
        version = result.get('VersionId')
        if type(version) is not str or not version or version == 'null':
            raise LimitError('development_artifact_version_missing')
        return {'key': key, 'version': version, 'sha256': sha256}

    def read(self, reference):
        sha256 = reference.get('sha256', '')
        if (type(sha256) is not str or not re.fullmatch('[a-f0-9]{64}', sha256)
                or reference.get('key') != 'development/' + sha256 + '.json'
                or type(reference.get('version')) is not str or not reference['version'] or reference['version'] == 'null'):
            raise LimitError('development_artifact_unbound')
        response = self.s3.get_object(Bucket=self.bucket, Key=reference['key'], VersionId=reference['version'],
                                      ExpectedBucketOwner=ACCOUNT)
        with response['Body'] as body:
            raw = body.read(1_048_577)
        if (len(raw) > 1_048_576 or response.get('VersionId') != reference['version']
                or hashlib.sha256(raw).hexdigest() != sha256):
            raise LimitError('development_artifact_drift')
        return raw


class CloudDevelopmentRunner:
    def __init__(self, lifecycle, s3, *, bucket, allowed=lambda job_id: False):
        if not isinstance(lifecycle, Ec2Lifecycle):
            raise CloudWorkerError('invalid_worker_lifecycle')
        self.lifecycle, self.s3 = lifecycle, s3
        self.allowed = allowed
        self.bucket = DevelopmentArtifacts(s3, bucket=bucket).bucket

    def start(self, job_id, value, *, deadline_ms):
        if self.allowed(job_id) is not True:
            raise CloudWorkerError('worker_admission_denied')
        value = validate_manifest(value)
        if type(deadline_ms) is not int or deadline_ms < 1:
            raise CloudWorkerError('invalid_worker_deadline')
        envelope = {'operation': 'hosted_development', 'manifest': value, 'deadline_ms': deadline_ms}
        raw = encoded(envelope)
        if len(raw) > 1_048_576:
            raise CloudWorkerError('invalid_worker_payload')
        payload_sha256 = hashlib.sha256(raw).hexdigest()
        # Create-only input. A lost upload/prepare response never starts a host.
        result = self.s3.put_object(Bucket=self.bucket, Key=f'jobs/{job_id}/input.json', Body=raw,
            ExpectedBucketOwner=ACCOUNT, ServerSideEncryption='AES256', IfNoneMatch='*',
            Metadata={'sha256': payload_sha256})
        if not result.get('VersionId') or result['VersionId'] == 'null':
            raise CloudWorkerError('worker_input_version_missing')
        self.lifecycle.journal.prepare(job_id, binding=self.lifecycle.binding(payload_sha256), payload_sha256=payload_sha256)
        if self.allowed(job_id) is not True:
            raise CloudWorkerError('worker_admission_denied')
        return self.lifecycle.launch(job_id, payload_sha256)

    def observe(self, job_id, *, cancel):
        saved = self.lifecycle._job(job_id)
        if saved.get('instance_id') is None:
            self.lifecycle.reconcile(job_id)
            saved = self.lifecycle._job(job_id)
        instance = self.lifecycle.inspect(job_id)
        termination = self.lifecycle.cancel(job_id) if cancel else None
        # Read input identity from its protected, create-only object. The exact
        # digest is independently bound into the lifecycle record and EC2 tags.
        response = self.s3.get_object(Bucket=self.bucket, Key=f'jobs/{job_id}/input.json', ExpectedBucketOwner=ACCOUNT)
        with response['Body'] as body:
            raw = body.read(1_048_577)
        if len(raw) > 1_048_576 or hashlib.sha256(raw).hexdigest() != saved['payload_sha256']:
            raise CloudWorkerError('worker_input_integrity_failed')
        envelope = json.loads(raw)
        value = validate_manifest(envelope['manifest'])
        result = {'instance_id': instance['InstanceId'], 'manifest_sha256': digest(value), 'cleanup_confirmed': False}
        receipt = None
        try:
            response = self.s3.get_object(Bucket=self.bucket, Key=f'jobs/{job_id}/receipt.json', ExpectedBucketOwner=ACCOUNT)
        except self.s3.exceptions.NoSuchKey:
            response = None
        if response is not None:
            with response['Body'] as body:
                # Malformed evidence must not prevent cleanup of the exact host.
                termination = self.lifecycle.cancel(job_id)
                receipt_raw = body.read(2_097_153)
            if len(receipt_raw) > 2_097_152 or not response.get('VersionId') or response['VersionId'] == 'null':
                raise CloudWorkerError('worker_receipt_version_missing')
            receipt = json.loads(receipt_raw)
            if (receipt.get('job_id') != job_id or receipt.get('instance_id') != instance['InstanceId']
                    or receipt.get('payload_sha256') != saved['payload_sha256']
                    or receipt.get('transport') != 'disposable_ec2'):
                raise CloudWorkerError('worker_receipt_identity_mismatch')
            result['report'] = receipt.get('development')
        # Always clean up a finished host, including a failed check. Termination
        # is limited to the exact owned instance by Ec2Lifecycle.cancel.
        if cancel or receipt is not None:
            result['cleanup_confirmed'] = termination['termination_confirmed']
        else:
            result['cleanup_confirmed'] = instance['State']['Name'] == 'terminated'
        if result['cleanup_confirmed']:
            self.lifecycle.journal.finish(job_id, instance_id=instance['InstanceId'],
                status='completed' if receipt is not None else 'cancelled' if cancel else 'failed',
                receipt_sha256=hashlib.sha256(receipt_raw).hexdigest() if receipt is not None else digest(result),
                cleanup_confirmed=True)
        return result
