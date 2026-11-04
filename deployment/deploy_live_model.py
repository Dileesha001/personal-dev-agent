"""Explicit owner deployment of reviewed T41 stages; never enables admission."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from .aws_session import setup_session
from .live_model import model_template, controller_template, live_application_template
from .package_live import package
from personal_dev_agent.live.operations import funding_reason


def deploy(phase, template_digest, code_digest, *, update_existing=False):
    from botocore.config import Config
    session = setup_session()
    options = Config(connect_timeout=5, read_timeout=35, retries={'total_max_attempts': 1})
    plan = session.client('freetier', region_name='us-east-1', config=options).get_account_plan_state()
    if funding_reason(plan, time.time()) is not None:
        raise RuntimeError('t41_funding_denied')
    preflight = json.loads(Path('.setup-temp/t41-preflight.json').read_text(encoding='utf-8'))
    factories = {'model': model_template, 'controller': controller_template, 'application': live_application_template}
    path = Path('deployment/live-' + phase + '.json')
    encoded = path.read_bytes()
    if hashlib.sha256(encoded).hexdigest() != template_digest or json.loads(encoded) != factories[phase]():
        raise RuntimeError('t41_template_drift')
    receipt_path = Path('.setup-temp/t41-deployment.json')
    receipt = json.loads(receipt_path.read_text()) if receipt_path.exists() else {'task': 'T41', 'stages': {}}
    def save():
        receipt_path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    config = json.loads(Path('.setup-temp/t41-config.json').read_text())
    if phase == 'controller':
        config['model_version_arn'] = receipt['stages']['model']['outputs']['ModelVersionArn']
    archive = Path('.setup-temp/t41-' + phase + '.zip')
    actual = package(archive, config)
    if actual != code_digest:
        raise RuntimeError('t41_code_drift')
    stack_name = {'model': 'personal-dev-agent-live-model-stage',
                  'controller': 'personal-dev-agent-live-controller-stage',
                  'application': 'personal-dev-agent-login'}[phase]
    cf = session.client('cloudformation', config=options)
    cf.validate_template(TemplateBody=encoded.decode())
    if phase in receipt['stages'] and not update_existing:
        raise RuntimeError('t41_stage_intent_exists_reconcile_before_retry')
    if update_existing:
        if phase != 'controller' or phase not in receipt['stages']:
            raise RuntimeError('t41_update_scope_denied')
        old_stack = cf.describe_stacks(StackName=receipt['stages'][phase]['stack_id'])['Stacks'][0]
        previous = cf.get_template(StackName=old_stack['StackId'])['TemplateBody']
        if isinstance(previous, str):
            previous = json.loads(previous)
        if old_stack['StackStatus'] not in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'} or previous != json.loads(encoded):
            raise RuntimeError('t41_controller_update_requires_same_stable_template')
        receipt.setdefault('prior_controller_deployments', []).append(receipt['stages'][phase])
    entry = {'stack_name': stack_name, 'template_sha256': template_digest,
             'code_sha256': actual, 'intent_at': datetime.now(timezone.utc).isoformat()}
    receipt['stages'][phase] = entry
    save()
    bucket = preflight['artifacts']['outputs']['Bucket']
    key = 'runtime/' + actual + '.zip'
    s3 = session.client('s3', config=Config(connect_timeout=10, read_timeout=60, retries={'total_max_attempts': 1}))
    encoded_sha = base64.b64encode(bytes.fromhex(actual)).decode()
    with archive.open('rb') as source:
        uploaded = s3.put_object(Bucket=bucket, Key=key, Body=source, ExpectedBucketOwner='145305170734',
            ServerSideEncryption='AES256', ChecksumSHA256=encoded_sha,
            Metadata={'sha256': actual, 'agent-purpose': 't41-reviewed-runtime'})
    version = uploaded.get('VersionId')
    if not version:
        raise RuntimeError('t41_package_version_missing')
    entry.update(code_bucket=bucket, code_key=key, code_version=version)
    save()
    parameters = [{'ParameterKey': 'CodeBucket', 'ParameterValue': bucket},
                  {'ParameterKey': 'CodeKey', 'ParameterValue': key},
                  {'ParameterKey': 'CodeVersion', 'ParameterValue': version}]
    if phase != 'application':
        parameters.extend([{'ParameterKey': 'CodeSha256', 'ParameterValue': encoded_sha},
                           {'ParameterKey': 'RuntimeTable', 'ParameterValue': config['runtime_table']}])
    else:
        parameters.append({'ParameterKey': 'OwnerSubject', 'UsePreviousValue': True})
    if phase == 'controller':
        parameters.extend([{'ParameterKey': name, 'ParameterValue': receipt['stages']['model']['outputs'][name]}
                           for name in ('ModelVersionArn', 'QueueArn')])
    request = dict(StackName=stack_name, TemplateBody=encoded.decode(), Parameters=parameters,
                   Capabilities=['CAPABILITY_NAMED_IAM'])
    if phase == 'application' or update_existing:
        result = cf.update_stack(**request)
    else:
        result = cf.create_stack(**request, Tags=[{'Key': 'AgentPurpose', 'Value': 't41-funded-text'}])
    entry.update(stack_id=result['StackId'], operation_id=result.get('OperationId'))
    save()
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        stack = cf.describe_stacks(StackName=result['StackId'])['Stacks'][0]
        status = stack['StackStatus']
        entry['status'] = status
        save()
        if status in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'}:
            entry['outputs'] = {item['OutputKey']: item['OutputValue'] for item in stack['Outputs']}
            save()
            print(json.dumps({'phase': phase, 'status': status, 'stack_id': result['StackId']}), flush=True)
            return
        if status.endswith(('FAILED', 'ROLLBACK_COMPLETE')):
            raise RuntimeError('t41_stack_failed_read_operation_events')
        time.sleep(3)
    raise RuntimeError('t41_stack_outcome_unconfirmed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['model', 'controller', 'application'])
    parser.add_argument('--apply-template-sha256', required=True)
    parser.add_argument('--apply-code-sha256', required=True)
    parser.add_argument('--update-existing', action='store_true', help='Controller code-only update under the identical deployed template')
    args = parser.parse_args()
    deploy(args.phase, args.apply_template_sha256, args.apply_code_sha256, update_existing=args.update_existing)


if __name__ == '__main__':
    main()
