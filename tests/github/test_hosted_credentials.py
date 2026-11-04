import copy
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.stub import Stubber
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from personal_dev_agent.github.auth import GitHubError, READ_PERMISSIONS, WRITE_PERMISSIONS, OWNER, OWNER_ID, REPOSITORY, REPOSITORY_ID
from personal_dev_agent.github.hosted import SecretBinding, PinnedAppSecret, HostedTokenBroker, runtime_secret, BROKER_ROLES
from personal_dev_agent.github.reader import APP_ID, INSTALLATION_ID


class HostedCredentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()

    def setUp(self):
        self.binding = SecretBinding('arn:aws:secretsmanager:ap-southeast-2:145305170734:secret:personal-dev-agent/connectors/github-ABC123', 'a'*32, 'Iv.test')
        self.sts, self.secrets = Mock(), Mock()
        self.sts.get_caller_identity.return_value = {'Account':'145305170734',
            'Arn':'arn:aws:sts::145305170734:assumed-role/'+BROKER_ROLES['read']+'/session'}
        self.response = {'ARN':self.binding.arn, 'VersionId':self.binding.version_id,
            'SecretString':json.dumps({'app_id':APP_ID,'client_id':self.binding.client_id,'pem':self.pem})}
        self.secrets.get_secret_value.return_value = self.response
        self.source = PinnedAppSecret(self.binding,self.sts,self.secrets,admitted=lambda:True)

    def test_pinned_secret_and_private_key_never_in_repr(self):
        credential = self.source.load()
        self.secrets.get_secret_value.assert_called_once_with(SecretId=self.binding.arn,VersionId=self.binding.version_id)
        self.assertNotIn(self.pem,repr(credential))
        self.assertEqual(credential.app_id,APP_ID)

    def test_wrong_account_setup_model_worker_and_other_broker_are_denied_before_secret(self):
        for role in ('AccountFullAccessRole','personal-dev-agent-model','personal-dev-agent-worker',BROKER_ROLES['publish']):
            with self.subTest(role=role):
                self.sts.get_caller_identity.return_value['Arn']='arn:aws:sts::145305170734:assumed-role/'+role+'/session'
                with self.assertRaisesRegex(GitHubError,'identity_mismatch'): self.source.load()
        self.sts.get_caller_identity.return_value['Account']='802823597623'
        with self.assertRaises(GitHubError): self.source.load()
        self.secrets.get_secret_value.assert_not_called()

    def test_disable_race_stops_before_read_or_before_returning_key(self):
        for responses, expected_reads in (([False],0),([True,False],0),([True,True,False],1)):
            self.secrets.reset_mock()
            source = PinnedAppSecret(self.binding,self.sts,self.secrets,admitted=Mock(side_effect=responses))
            with self.assertRaisesRegex(GitHubError,'disabled'): source.load()
            self.assertEqual(self.secrets.get_secret_value.call_count,expected_reads)

    def test_response_drift_and_malformed_secret_fail_with_fixed_safe_error(self):
        for field,value in (('ARN',self.binding.arn+'x'),('VersionId','b'*32),('SecretString','secret-marker'),
                ('SecretString','{"app_id":1,"app_id":2}'),('SecretString','x'*20001)):
            result=copy.deepcopy(self.response); result[field]=value
            self.secrets.get_secret_value.return_value=result
            with self.assertRaisesRegex(GitHubError,'^github_hosted_secret_invalid$'): self.source.load()

    def test_invalid_binding_refuses_foreign_regions_accounts_and_unpinned_versions(self):
        for arn,version in ((self.binding.arn.replace('145305170734','802823597623'),'a'*32),
                (self.binding.arn.replace('ap-southeast-2','us-east-1'),'a'*32),
                (self.binding.arn,'AWSCURRENT'),(self.binding.arn.replace('/github','/other'),'a'*32)):
            with self.assertRaises(GitHubError): SecretBinding(arn,version,'Iv.test')

    def test_real_sdk_secret_read_uses_exact_version_and_denial_does_not_retry(self):
        session=boto3.Session(region_name='ap-southeast-2',aws_access_key_id='test',aws_secret_access_key='test')
        client=session.client('secretsmanager')
        source=PinnedAppSecret(self.binding,self.sts,client,admitted=lambda:True)
        params={'SecretId':self.binding.arn,'VersionId':self.binding.version_id}
        with Stubber(client) as stub:
            stub.add_response('get_secret_value',self.response,params)
            self.assertEqual(source.load().app_id,APP_ID)
            stub.add_client_error('get_secret_value',service_error_code='AccessDeniedException',expected_params=params)
            with self.assertRaisesRegex(GitHubError,'^github_hosted_secret_unavailable$'): source.load()
            stub.assert_no_pending_responses()

    def test_runtime_factory_refuses_long_term_credentials_and_never_uses_ambient_endpoint(self):
        from types import SimpleNamespace
        session=Mock()
        session.get_credentials.return_value.get_frozen_credentials.return_value=SimpleNamespace(
            access_key='temporary',secret_key='private',token=None)
        with self.assertRaises(GitHubError): runtime_secret(self.binding,admitted=lambda:True,session=session)
        session.client.assert_not_called()
        session.get_credentials.return_value.get_frozen_credentials.return_value.token='session-token'
        with patch('personal_dev_agent.adapters.models.bedrock_transport._bound_client'):
            runtime_secret(self.binding,admitted=lambda:True,session=session)
        for call in session.client.call_args_list:
            self.assertTrue(call.kwargs['endpoint_url'].endswith('.ap-southeast-2.amazonaws.com'))
            self.assertEqual(call.kwargs['aws_session_token'],'session-token')
            self.assertEqual(call.kwargs['config'].retries['total_max_attempts'],1)
            self.assertTrue(call.kwargs['config'].ignore_configured_endpoint_urls)

    def api(self, permissions=READ_PERMISSIONS):
        api=Mock()
        def request(method,path,bearer=None,body=None):
            if method=='POST':
                self.assertEqual(body['repository_ids'],[REPOSITORY_ID])
                self.assertEqual(body['permissions'],permissions)
                return {'token':'fixture-token-'+'x'*30,'permissions':permissions,
                        'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=59)).isoformat()}
            if method=='DELETE': return {}
            return {'total_count':1,'repositories':[{'id':REPOSITORY_ID,'full_name':REPOSITORY,'private':True,
                'owner':{'login':OWNER,'id':OWNER_ID,'type':'User'}}]}
        api.request.side_effect=request
        return api

    @patch('personal_dev_agent.github.hosted.AppAuthentication')
    def test_read_broker_downscopes_and_revokes_scoped_token(self, verifier):
        verifier.return_value.verify.return_value={'installation_id':INSTALLATION_ID}
        api=self.api()
        with HostedTokenBroker(self.source,api=api).issue() as token:
            self.assertNotIn(token.token,repr(token))
            self.assertEqual(token.purpose,'read')
        api.request.assert_any_call('DELETE','/installation/token','fixture-token-'+'x'*30)
        self.assertIsNone(token.token)
        self.assertEqual(verifier.call_args.kwargs['permissions'],WRITE_PERMISSIONS)

    def test_publish_broker_cannot_issue_without_exact_trusted_authorization(self):
        binding=SecretBinding(self.binding.arn,self.binding.version_id,self.binding.client_id,'publish')
        source=PinnedAppSecret(binding,self.sts,self.secrets,admitted=lambda:True)
        with self.assertRaisesRegex(GitHubError,'approval_required'): HostedTokenBroker(source,api=self.api()).issue()
        self.secrets.get_secret_value.assert_not_called()

    @patch('personal_dev_agent.github.hosted.AppAuthentication')
    def test_revocation_during_publication_token_mint_revokes_token_before_return(self, verifier):
        verifier.return_value.verify.return_value={'installation_id':INSTALLATION_ID}
        binding=SecretBinding(self.binding.arn,self.binding.version_id,self.binding.client_id,'publish')
        self.sts.get_caller_identity.return_value['Arn']='arn:aws:sts::145305170734:assumed-role/'+BROKER_ROLES['publish']+'/session'
        source=PinnedAppSecret(binding,self.sts,self.secrets,admitted=lambda:True)
        api=self.api(WRITE_PERMISSIONS)
        with self.assertRaises(GitHubError):
            HostedTokenBroker(source,api=api,publish_authorized=Mock(side_effect=[True,True,False])).issue()
        self.assertEqual(api.request.call_args.args[0],'DELETE')

    @patch('personal_dev_agent.github.hosted.AppAuthentication')
    def test_post_mint_scope_drift_revokes_before_failure(self, verifier):
        verifier.return_value.verify.return_value={'installation_id':INSTALLATION_ID}
        api=self.api()
        original=api.request.side_effect
        def drift(method,path,bearer=None,body=None):
            value=original(method,path,bearer,body)
            if method=='GET': value['total_count']=2
            return value
        api.request.side_effect=drift
        with self.assertRaises(GitHubError): HostedTokenBroker(self.source,api=api).issue()
        self.assertEqual(api.request.call_args.args[0],'DELETE')
