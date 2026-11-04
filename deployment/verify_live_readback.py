"""Read-only T41 deployed artifact and retained authority verification."""
import base64
from datetime import datetime, timezone
import json
from pathlib import Path

from .aws_session import setup_session
from personal_dev_agent.live.cloud_usage import DynamoRecords


def main():
    from botocore.config import Config
    session = setup_session()
    options = Config(connect_timeout=3, read_timeout=10,
        retries={'total_max_attempts': 1}, ignore_configured_endpoint_urls=True)
    def client(name):
        return session.client(name, region_name='ap-southeast-2', config=options)
    cfn, lam, iam, ddb = map(client, ['cloudformation', 'lambda', 'iam', 'dynamodb'])
    journal = json.loads(Path('.setup-temp/t41-deployment.json').read_text())
    report = {'task': 'T41', 'observed_at': datetime.now(timezone.utc).isoformat(),
              'read_only': True, 'stacks': {}, 'functions': {}, 'roles': {}, 'jobs': {}}
    checks = {}
    for stage, entry in journal['stages'].items():
        stack = cfn.describe_stacks(StackName=entry['stack_name'])['Stacks'][0]
        template = cfn.get_template(StackName=entry['stack_name'])['TemplateBody']
        if isinstance(template, str):
            template = json.loads(template)
        expected = json.loads(Path('deployment/live-' + stage + '.json').read_text())
        same = template == expected
        checks['stack_' + stage] = same and stack['StackStatus'] in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'}
        report['stacks'][stage] = {'status': stack['StackStatus'], 'template_matches': same,
                                 'template_sha256': entry['template_sha256']}
    for suffix in ['model', 'relay', 'controller', 'starter']:
        name = 'personal-dev-agent-live-' + suffix
        version = '1' if suffix == 'model' else '2' if suffix == 'controller' else None
        args = {'FunctionName': name}
        if version:
            args['Qualifier'] = version
        function = lam.get_function_configuration(**args)
        digest = base64.b64decode(function['CodeSha256']).hex()
        expected = journal['stages']['model' if suffix in {'model', 'relay'} else 'controller']['code_sha256']
        concurrency = lam.get_function_concurrency(FunctionName=name).get('ReservedConcurrentExecutions')
        checks['code_' + suffix] = digest == expected and concurrency == 1
        report['functions'][suffix] = {'code_sha256': digest, 'version': function['Version'],
                                      'reserved_concurrency': concurrency}
        if suffix == 'starter':
            checks['pinned_controller'] = function['Environment']['Variables']['T41_COORDINATOR_VERSION_ARN'] == journal['stages']['controller']['outputs']['ControllerVersionArn']
        if suffix == 'controller':
            report['functions'][suffix]['durable_config'] = function.get('DurableConfig')
        role = iam.get_role(RoleName=name)['Role']
        trust = role['AssumeRolePolicyDocument']['Statement']
        boundary_arn = role['PermissionsBoundary']['PermissionsBoundaryArn']
        policy = iam.get_policy(PolicyArn=boundary_arn)['Policy']
        boundary = iam.get_policy_version(PolicyArn=boundary_arn, VersionId=policy['DefaultVersionId'])['PolicyVersion']['Document']
        inline_names = iam.list_role_policies(RoleName=name)['PolicyNames']
        inline = [iam.get_role_policy(RoleName=name, PolicyName=n)['PolicyDocument'] for n in inline_names]
        role_ok = (all(s['Principal'] == {'Service': 'lambda.amazonaws.com'} for s in trust)
                   and len(inline) == 1 and inline[0] == boundary)
        checks['role_' + suffix] = role_ok
        report['roles'][suffix] = {'lambda_only_trust_and_matching_boundary': role_ok,
                                  'boundary_arn': boundary_arn}
    table = ddb.describe_table(TableName='personal-dev-agent-live-control')['Table']
    ttl = ddb.describe_time_to_live(TableName=table['TableName'])['TimeToLiveDescription']['TimeToLiveStatus']
    checks['retained_authority'] = table['TableStatus'] == 'ACTIVE' and ttl == 'DISABLED' and table['SSEDescription']['Status'] == 'ENABLED'
    records = DynamoRecords(ddb, table['TableName'])
    control = records.get('control')
    report['authority'] = {'enabled': control['enabled'], 'active_job': control['active'],
                           'ttl_status': ttl, 'table_status': table['TableStatus']}
    checks['admission_closed'] = not control['enabled'] and not control['active']
    for source in ['automated-live', 'browser-live']:
        receipt = json.loads(Path('.setup-temp/t41-' + source + '.json').read_text())
        job = records.get('job#' + receipt['job_id'])
        # Save bounded state only; never prompts, response text or credential material.
        report['jobs'][source] = {k: job.get(k) for k in ['phase', 'state', 'pending', 'cost']}
        checks['saved_' + source] = job.get('phase') == 'completed' and bool(job.get('result_text'))
    calls = ddb.query(TableName=table['TableName'], Select='COUNT', ConsistentRead=True,
        KeyConditionExpression='pk = :pk AND begins_with(sk, :prefix)',
        ExpressionAttributeValues={':pk': {'S': 'live#v1'}, ':prefix': {'S': 'call#'}})
    report['provider_permits'] = calls['Count']
    checks['bounded_calls'] = calls['Count'] == 2 and not calls.get('LastEvaluatedKey')
    report['checks'] = checks
    report['all_passed'] = all(checks.values())
    Path('.setup-temp/t41-final-readback.json').write_text(json.dumps(report, indent=2, default=str) + '\n')
    print(json.dumps(report, default=str))
    if not report['all_passed']:
        raise RuntimeError('final_readback_failed')


if __name__ == '__main__':
    main()
