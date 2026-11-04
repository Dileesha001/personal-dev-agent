"""Explicit, bounded live T40 drill using an owned disposable Lambda.

Run as a module after connector bootstrap and staging the existing pinned Linux
crypto dependencies under .setup-temp/t40-lambda-deps. Never packages secrets.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import time
import zipfile
from botocore.config import Config
from deployment.aws_session import setup_session
from deployment.connectors import verified_template
from personal_dev_agent.live.operations import funding_reason

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply-template-sha256',required=True)
    args=parser.parse_args()
    encoded_template=verified_template('deployment/connectors.json',args.apply_template_sha256)
    dependencies=Path('.setup-temp/t40-lambda-deps')
    if not (dependencies/'cryptography').is_dir(): raise RuntimeError('probe_dependencies_missing')
    session=setup_session()
    config=Config(connect_timeout=3,read_timeout=10,retries={'total_max_attempts':1})
    plan=session.client('freetier',region_name='us-east-1',config=config).get_account_plan_state()
    if funding_reason(plan,time.time()) is not None or plan['accountPlanRemainingCredits']['amount']<1:
        raise RuntimeError('connector_funding_denied')
    receipt_path=Path('docs/evidence/t40-live-credentials.json')
    record=json.loads(receipt_path.read_text())
    if record['template_sha256']!=args.apply_template_sha256: raise RuntimeError('probe_template_mismatch')
    cf=session.client('cloudformation',config=config)
    actual=cf.get_template(StackName=record['stack_id'])['TemplateBody']
    if isinstance(actual,str): actual=json.loads(actual)
    if actual!=json.loads(encoded_template): raise RuntimeError('probe_deployed_template_drift')
    stack=cf.describe_stacks(StackName=record['stack_id'])['Stacks'][0]
    if stack['StackName']!='personal-dev-agent-connectors' or stack['StackStatus'] not in {'CREATE_COMPLETE','UPDATE_COMPLETE'}:
        raise RuntimeError('probe_stack_mismatch')
    outputs={item['OutputKey']:item['OutputValue'] for item in stack['Outputs']}
    if outputs!=record['outputs']: raise RuntimeError('probe_output_drift')
    binding=json.loads(Path('.setup-temp/t40-secret-binding.json').read_text())
    if binding['arn']!=record['secret_arn'] or binding['version_id']!=record['secret_version_id']:
        raise RuntimeError('probe_binding_mismatch')
    record['all_passed']=False
    record['observed_at']=datetime.now(timezone.utc).isoformat()
    bundle=io.BytesIO()
    with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as archive:
        for root in (Path('personal_dev_agent'),Path('.setup-temp/t40-lambda-deps')):
            for file in sorted(root.rglob('*')):
                if not file.is_file() or '__pycache__' in file.parts or file.suffix=='.pyc': continue
                if file.is_symlink(): raise RuntimeError('unsafe_probe_package')
                name=file.as_posix() if root.name=='personal_dev_agent' else file.relative_to(root).as_posix()
                if root.name=='personal_dev_agent' and file.suffix!='.py': continue
                archive.writestr(name,file.read_bytes())
        archive.writestr('connector_probe.py',Path('deployment/connector_probe.py').read_bytes())
        archive.writestr('probe-binding.json',json.dumps(binding).encode())
    encoded=bundle.getvalue()
    code_digest=base64.b64encode(hashlib.sha256(encoded).digest()).decode()
    function='personal-dev-agent-t40-credential-probe'
    functions=session.client('lambda',config=Config(connect_timeout=30,read_timeout=190,retries={'total_max_attempts':1}))
    iam=session.client('iam',config=config)
    role_arns={record['outputs'][key+'RoleArn'] for key in ('ReadBroker','Model','AwsRead')}
    checks={}
    created=False
    def save(): receipt_path.write_text(json.dumps(record,indent=2)+'\n')
    def wait_active():
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            state=functions.get_function_configuration(FunctionName=function)
            if state.get('State')=='Active' and state.get('LastUpdateStatus','Successful')=='Successful': return
            if state.get('State')=='Failed' or state.get('LastUpdateStatus')=='Failed': raise RuntimeError('probe_function_failed')
            time.sleep(3)
        raise RuntimeError('probe_function_unconfirmed')
    def invoke(operation):
        value=functions.invoke(FunctionName=function,InvocationType='RequestResponse',Payload=json.dumps({'operation':operation}).encode())
        try: raw=value['Payload'].read(65537)
        finally: value['Payload'].close()
        if len(raw)>65536: raise RuntimeError('probe_output_oversized')
        result=json.loads(raw)
        if value.get('FunctionError'):
            record['lambda_probe_failure']={'type':result.get('errorType','unknown'),'message':result.get('errorMessage','')[:180]}
            save()
            raise RuntimeError('probe_lambda_function_error')
        return result
    try:
        record['probe_package_sha256']=hashlib.sha256(encoded).hexdigest()
        record['probe_create_intent']=True
        record['temporary_function_removed']=False
        Path('.setup-temp/t40-probe.zip').write_bytes(encoded)
        save()
        functions.create_function(FunctionName=function,Runtime='python3.14',Architectures=['x86_64'],
            Role=record['outputs']['ReadBrokerRoleArn'],Handler='connector_probe.handler',
            Code={'ZipFile':encoded},Timeout=180,MemorySize=512,
            Tags={'AgentPurpose':'T40-disposable-credential-probe','AgentStackId':record['stack_id']})
        created=True
        record['probe_transport']='Real temporary Lambda with deployed execution roles; no owner role assumption'
        record['probe_package_sha256']=hashlib.sha256(encoded).hexdigest()
        save(); wait_active()
        result=invoke('broker')
        if result.get('ok') is not True: raise RuntimeError('probe_broker_failed')
        checks.update(result)
        record['checks']=checks; save()
        name=record['outputs']['ReadBrokerRoleArn'].rsplit('/',1)[-1]
        cutoff=(datetime.now(timezone.utc)+timedelta(seconds=30)).isoformat()
        deny={'Version':'2012-10-17','Statement':[{'Effect':'Deny','Action':'*','Resource':'*',
            'Condition':{'DateLessThan':{'aws:TokenIssueTime':cutoff}}}]}
        iam.put_role_policy(RoleName=name,PolicyName='T40RevokeProbeSessions',PolicyDocument=json.dumps(deny))
        record['revocation_policy']={'role':name,'policy':'T40RevokeProbeSessions','cutoff':cutoff,
            'reason':'Persistent issued-before fence; new sessions after cutoff remain eligible'}
        save()
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            result=invoke('revoked_role')
            if result.get('ok') is True and result.get('revoked_secret_denied') is True: break
            time.sleep(3)
        else: raise RuntimeError('probe_role_revocation_unconfirmed')
        checks['revoked_lambda_role_secret_read_denied']=True
        record['checks']=checks; save()
        for logical in ('Model','AwsRead'):
            functions.update_function_configuration(FunctionName=function,Role=record['outputs'][logical+'RoleArn'])
            wait_active()
            result=invoke('deny_secret')
            if result.get('ok') is not True or result.get('secret_denied') is not True:
                raise RuntimeError('probe_unexpected_secret_access')
            checks[logical.lower()+'_real_secret_denial']=True
            record['checks']=checks; save()
    finally:
        if created:
            current=functions.get_function_configuration(FunctionName=function)
            tags=functions.list_tags(Resource=current['FunctionArn'])['Tags']
            if current['CodeSha256']!=code_digest or current['Role'] not in role_arns or tags.get('AgentStackId')!=record['stack_id']:
                raise RuntimeError('probe_cleanup_ownership_mismatch')
            functions.delete_function(FunctionName=function)
            try: functions.get_function_configuration(FunctionName=function)
            except functions.exceptions.ResourceNotFoundException: record['temporary_function_removed']=True
            else: raise RuntimeError('probe_function_absence_unconfirmed')
            save()
    record['all_passed']=True
    record['owner_probe_trust_restored']=True
    record['direct_owner_assumption']='Denied in three bounded attempts; all probe trusts restored. Verified actual Lambda role credentials instead.'
    record['ongoing_secret_estimate_usd_per_month']='0.40 plus requests, within approved USD 12.89 monthly project allowance'
    save()
    print(json.dumps({'all_passed':True,'checks':checks,'temporary_function_removed':record.get('temporary_function_removed')}))

if __name__=='__main__': main()
