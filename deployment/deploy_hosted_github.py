"""Apply only the exact reviewed T42 artifacts; never enables model admission."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from .aws_session import setup_session
from .hosted_github import FACTORIES
from .package_hosted_github import package
from personal_dev_agent.live.cloud_usage import DynamoRecords
from personal_dev_agent.live.operations import funding_reason

STACKS = {'connectors': 'personal-dev-agent-connectors', 'reader': 'personal-dev-agent-github-reader',
          'model': 'personal-dev-agent-live-model-stage', 'controller': 'personal-dev-agent-live-controller-stage',
          'application': 'personal-dev-agent-login'}


def main():
    from botocore.config import Config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=STACKS)
    parser.add_argument('--apply-review-sha256', required=True)
    args = parser.parse_args()
    raw = Path('.setup-temp/t42-review.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.apply_review_sha256:
        raise RuntimeError('t42_review_drift')
    review = json.loads(raw)
    approval = json.loads(Path('docs/evidence/t42-owner-deployment-approval.json').read_text())
    if approval.get('review_sha256') != args.apply_review_sha256 or approval.get('approved') is not True:
        raise RuntimeError('t42_deployment_approval_missing')
    name = args.phase
    expected = review['artifacts'][name]
    encoded = Path('deployment/t42-' + name + '.json').read_bytes()
    if hashlib.sha256(encoded).hexdigest() != expected['template_sha256'] or json.loads(encoded) != FACTORIES[name]():
        raise RuntimeError('t42_template_drift')
    archive = Path('.setup-temp/t42-' + name + '.zip')
    if name != 'connectors':
        config = json.loads(Path('.setup-temp/t42-' + name + '-config.json').read_text())
        if package(archive, config) != expected['code_sha256']:
            raise RuntimeError('t42_code_drift')
    session = setup_session()
    options = Config(connect_timeout=4, read_timeout=35, retries={'total_max_attempts': 1}, ignore_configured_endpoint_urls=True)
    def client(service, region='ap-southeast-2'):
        return session.client(service, region_name=region, config=options)
    plan = client('freetier', 'us-east-1').get_account_plan_state()
    if funding_reason(plan, time.time()) is not None:
        raise RuntimeError('t42_funding_denied')
    control = DynamoRecords(client('dynamodb'), 'personal-dev-agent-live-control').get('control')
    if control['enabled'] or control['active']:
        raise RuntimeError('t42_deploy_requires_closed_admission_and_no_active_job')
    receipt_path = Path('.setup-temp/t42-deployment.json')
    receipt = json.loads(receipt_path.read_text()) if receipt_path.exists() else {'task': 'T42', 'stages': {}}
    if name in receipt['stages']:
        raise RuntimeError('t42_stage_intent_exists_reconcile_without_repeating')
    order = list(STACKS)
    if any(receipt['stages'].get(p, {}).get('status') not in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'} for p in order[:order.index(name)]):
        raise RuntimeError('t42_prior_stage_not_complete')
    cf = client('cloudformation')
    cf.validate_template(TemplateBody=encoded.decode())
    entry = {'stack_name': STACKS[name], **expected, 'intent_at': datetime.now(timezone.utc).isoformat()}
    receipt['stages'][name] = entry
    def save(): receipt_path.write_text(json.dumps(receipt, indent=2) + '\n')
    save()
    runtime_table = json.loads(Path('.setup-temp/t41-config.json').read_text())['runtime_table']
    parameters = []
    if name != 'reader' and name != 'application':
        parameters.append({'ParameterKey': 'RuntimeTable', 'ParameterValue': runtime_table})
    if name != 'connectors':
        bucket = json.loads(Path('.setup-temp/t41-preflight.json').read_text())['artifacts']['outputs']['Bucket']
        key = 'runtime/' + expected['code_sha256'] + '.zip'
        encoded_sha = base64.b64encode(bytes.fromhex(expected['code_sha256'])).decode()
        with archive.open('rb') as source:
            response = client('s3').put_object(Bucket=bucket, Key=key, Body=source,
                ExpectedBucketOwner='145305170734', ServerSideEncryption='AES256', ChecksumSHA256=encoded_sha,
                Metadata={'sha256': expected['code_sha256'], 'agent-purpose': 't42-reviewed-runtime'})
        version = response.get('VersionId')
        if not version: raise RuntimeError('t42_code_version_missing')
        entry.update(code_bucket=bucket, code_key=key, code_version=version)
        save()
        parameters.extend([{'ParameterKey': 'CodeBucket', 'ParameterValue': bucket},
            {'ParameterKey': 'CodeKey', 'ParameterValue': key}, {'ParameterKey': 'CodeVersion', 'ParameterValue': version}])
        if name != 'application': parameters.append({'ParameterKey': 'CodeSha256', 'ParameterValue': encoded_sha})
    if name == 'model':
        reader = receipt['stages']['reader']['outputs']['ReaderVersionArn']
        if reader != 'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-github-reader:1':
            raise RuntimeError('t42_unreviewed_reader_version')
        parameters.append({'ParameterKey': 'ReaderVersionArn', 'ParameterValue': reader})
    if name == 'controller':
        model = receipt['stages']['model']['outputs']['ModelVersionArn']
        if model != 'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-live-model:2':
            raise RuntimeError('t42_unreviewed_model_version')
        parameters.extend([{'ParameterKey': 'ModelVersionArn', 'ParameterValue': model},
            {'ParameterKey': 'QueueArn', 'ParameterValue': receipt['stages']['model']['outputs']['QueueArn']}])
    if name == 'application': parameters.append({'ParameterKey': 'OwnerSubject', 'UsePreviousValue': True})
    request = dict(StackName=STACKS[name], TemplateBody=encoded.decode(), Parameters=parameters)
    if name != 'reader': request['Capabilities'] = ['CAPABILITY_NAMED_IAM']
    response = cf.create_stack(**request) if name == 'reader' else cf.update_stack(**request)
    entry.update(stack_id=response['StackId'], operation_id=response.get('OperationId'))
    save()
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        stack = cf.describe_stacks(StackName=entry['stack_id'])['Stacks'][0]
        entry['status'] = stack['StackStatus']; save()
        if entry['status'] in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'}:
            entry['outputs'] = {o['OutputKey']: o['OutputValue'] for o in stack.get('Outputs', [])}; save()
            print(json.dumps({'phase': name, 'status': entry['status']}), flush=True)
            return
        if entry['status'].endswith(('FAILED', 'ROLLBACK_COMPLETE')):
            raise RuntimeError('t42_stack_failed_inspect_operation_events')
        time.sleep(3)
    raise RuntimeError('t42_stack_outcome_unknown_inspect_without_retry')


if __name__ == '__main__': main()
