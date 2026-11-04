"""Explicit owner T40 connector-stack and private-secret bootstrap.

Creates only the reviewed connector stack, privately copies the existing App
credential into its exact secret. Use verify_connector_lambda separately for
actual execution-role probes. No model invocation or repository write.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
import uuid

from botocore.config import Config

from deployment.aws_session import setup_session
from deployment.connectors import verified_template
from personal_dev_agent.github.hosted import SecretBinding
from personal_dev_agent.github.vault import CredentialVault
from personal_dev_agent.live.operations import funding_reason


def wait_stack(cf, stack_id):
    deadline=time.monotonic()+300
    while time.monotonic()<deadline:
        stack=cf.describe_stacks(StackName=stack_id)['Stacks'][0]
        if stack['StackStatus'] in {'CREATE_COMPLETE','UPDATE_COMPLETE'}: return stack
        if stack['StackStatus'].endswith(('FAILED','ROLLBACK_COMPLETE')):
            raise RuntimeError('connector_stack_failed')
        time.sleep(3)
    raise RuntimeError('connector_stack_unconfirmed')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply-template-sha256',required=True)
    parser.add_argument('--report',type=Path,default=Path('docs/evidence/t40-live-credentials.json'))
    parser.add_argument('--resume',action='store_true',help='Reuse the exact recorded stack/version; never create it again')
    args=parser.parse_args()
    encoded=verified_template('deployment/connectors.json',args.apply_template_sha256)
    session=setup_session()
    options=Config(connect_timeout=3,read_timeout=10,retries={'total_max_attempts':1})
    plan=session.client('freetier',region_name='us-east-1',config=options).get_account_plan_state()
    if funding_reason(plan,time.time()) is not None or plan['accountPlanRemainingCredits']['amount']<1:
        raise RuntimeError('connector_funding_denied')
    # This operation is owner-authorized under the recorded USD 12.89/month
    # project allowance, not automatic runtime admission or an account upgrade.
    approval=json.loads(Path('docs/evidence/t39-owner-approval.json').read_text())
    if approval['approved_monthly_project_allowance_usd']!='12.89':
        raise RuntimeError('connector_owner_allowance_missing')
    cf=session.client('cloudformation',config=options)
    cf.validate_template(TemplateBody=encoded.decode())
    if args.resume:
        created=json.loads(Path('.setup-temp/t40-stack.json').read_text())
        if not created['StackId'].startswith('arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-connectors/'):
            raise RuntimeError('connector_resume_stack_mismatch')
        current=cf.get_template(StackName=created['StackId'])['TemplateBody']
        if isinstance(current,str): current=json.loads(current)
        if current!=json.loads(encoded): raise RuntimeError('connector_deployed_template_drift')
    else:
        created=cf.create_stack(StackName='personal-dev-agent-connectors',TemplateBody=encoded.decode(),
            Capabilities=['CAPABILITY_NAMED_IAM'],Tags=[{'Key':'AgentPurpose','Value':'scoped-connectors'}])
        Path('.setup-temp/t40-stack.json').write_text(json.dumps(created,default=str))
        print(json.dumps({'phase':'connector_stack_created','stack_id':created['StackId']}),flush=True)
    stack=wait_stack(cf,created['StackId'])
    outputs={item['OutputKey']:item['OutputValue'] for item in stack['Outputs']}
    secret_arn=outputs['SecretArn']
    credential=CredentialVault(Path.cwd()).load()
    secrets=session.client('secretsmanager',config=options)
    if args.resume:
        binding=SecretBinding(**json.loads(Path('.setup-temp/t40-secret-binding.json').read_text()))
        if binding.arn!=secret_arn or binding.client_id!=credential.client_id:
            raise RuntimeError('connector_resume_binding_mismatch')
        version={'VersionId':binding.version_id}
    else:
        version=secrets.put_secret_value(SecretId=secret_arn,ClientRequestToken=uuid.uuid4().hex,
            SecretString=json.dumps({'app_id':credential.app_id,'client_id':credential.client_id,'pem':credential.pem}))
        binding=SecretBinding(secret_arn,version['VersionId'],credential.client_id)
        Path('.setup-temp/t40-secret-binding.json').write_text(json.dumps(vars(binding),indent=2))
    record={'task':'T40','observed_at':datetime.now(timezone.utc).isoformat(),'account_id':'145305170734',
        'region':'ap-southeast-2','stack_id':stack['StackId'],'template_sha256':args.apply_template_sha256,
        'secret_arn':secret_arn,'secret_version_id':version['VersionId'],'app_key_saved_privately':True,
        'outputs':outputs,'inference_calls':0,'repository_writes':False,'chat_live_enabled':False}
    def save(): args.report.write_text(json.dumps(record,indent=2)+'\n')
    save()
    print(json.dumps({'bootstrap_complete':True,'live_checks_pending':True}))


if __name__=='__main__':
    main()
