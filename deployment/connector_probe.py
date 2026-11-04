"""Temporary T40 Lambda probe. Safe booleans only; never return credentials."""
import json
from pathlib import Path
import time

from personal_dev_agent.github.auth import GitHubAPI, GitHubError
from personal_dev_agent.github.hosted import SecretBinding, runtime_secret, HostedTokenBroker
from personal_dev_agent.github.reader import PREFIX
from personal_dev_agent.live.limits import SHUTDOWN


class BoundedProbeAPI(GitHubAPI):
    def __init__(self):
        super().__init__()
        self.deadline=time.monotonic()+90
        self.calls=0

    def request(self, method, path, bearer=None, body=None):
        if method!='DELETE' and (time.monotonic()>=self.deadline or self.calls>=30):
            raise GitHubError('github_probe_deadline')
        self.calls+=1
        return super().request(method,path,bearer,body)


def handler(event, context):
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError
    if not isinstance(event,dict) or set(event)!={'operation'} or event['operation'] not in {'broker','deny_secret','revoked_role'}:
        return {'ok':False,'error':'invalid_probe'}
    binding=SecretBinding(**json.loads(Path(__file__).with_name('probe-binding.json').read_text()))
    if event['operation']=='deny_secret':
        client=boto3.client('secretsmanager',region_name='ap-southeast-2',config=Config(
            connect_timeout=2,read_timeout=4,retries={'total_max_attempts':1}))
        try: client.get_secret_value(SecretId=binding.arn,VersionId=binding.version_id)
        except ClientError as error:
            return {'ok':error.response['Error']['Code'] in {'AccessDenied','AccessDeniedException'},
                    'secret_denied':True}
        return {'ok':False,'secret_denied':False}
    source=runtime_secret(binding,admitted=lambda:time.time()<SHUTDOWN)
    if event['operation']=='revoked_role':
        try: source.load()
        except GitHubError as error:
            return {'ok':str(error)=='github_hosted_secret_unavailable','revoked_secret_denied':True}
        return {'ok':False,'revoked_secret_denied':False}
    api=BoundedProbeAPI()
    with HostedTokenBroker(source,api=api).issue() as token:
        api.request('GET',PREFIX,token.token)
        revoked=token.token
    try: api.request('GET',PREFIX,revoked)
    except GitHubError as error:
        if str(error)=='github_http_401':
            return {'ok':True,'pinned_broker_read':True,'scoped_read_token':True,'revoked_token_remote_denial':'github_http_401'}
    return {'ok':False,'error':'revocation_unconfirmed'}
