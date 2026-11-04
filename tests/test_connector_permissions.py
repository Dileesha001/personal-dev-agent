import unittest
import hashlib
import json
from pathlib import Path
import tempfile
from deployment.connectors import template


class ConnectorPermissionTests(unittest.TestCase):
    def test_dispatch_digest_binds_reviewed_bytes_and_generator_semantics(self):
        from deployment.connectors import verified_template
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'template.json'
            for newline in ('\n','\r\n'):
                encoded=json.dumps(template(),indent=2).replace('\n',newline).encode()
                path.write_bytes(encoded)
                digest=hashlib.sha256(encoded).hexdigest()
                self.assertEqual(verified_template(path,digest),encoded)
                with self.assertRaisesRegex(RuntimeError,'digest_mismatch'): verified_template(path,'0'*64)
            changed=template(); changed['Resources']['AppSecret']['Properties']['Name']='outside'
            encoded=json.dumps(changed).encode(); path.write_bytes(encoded)
            with self.assertRaisesRegex(RuntimeError,'digest_mismatch'):
                verified_template(path,hashlib.sha256(encoded).hexdigest())

    def test_secret_is_retained_placeholder_with_explicit_broker_only_reads(self):
        resources=template()['Resources']
        secret=resources['AppSecret']
        self.assertEqual(secret['DeletionPolicy'],'Retain')
        self.assertNotIn('SecretString',secret['Properties'])
        policy=resources['SecretAccessBoundary']['Properties']['ResourcePolicy']['Statement'][0]
        self.assertEqual(policy['Effect'],'Deny')
        self.assertIn('aws:PrincipalArn',policy['Condition']['ArnNotEquals'])

    def test_no_functions_or_execution_and_separate_service_roles(self):
        resources=template()['Resources']
        self.assertFalse(any(r['Type']=='AWS::Lambda::Function' for r in resources.values()))
        for name in ('ReadBroker','PublishBroker','Model','AwsRead'):
            role=resources[name+'Role']['Properties']
            self.assertEqual(role['PermissionsBoundary'],{'Ref':name+'Boundary'})
            trust=role['AssumeRolePolicyDocument']['Statement']
            self.assertEqual(trust,[{'Effect':'Allow','Principal':{'Service':'lambda.amazonaws.com'},'Action':'sts:AssumeRole'}])
            policy=role['Policies'][0]['PolicyDocument']
            self.assertTrue(any(s.get('NotAction') and s['Effect']=='Deny' for s in policy['Statement']))

    def test_model_and_aws_read_explicitly_deny_secret_access(self):
        for name in ('Model','AwsRead'):
            policy=template()['Resources'][name+'Boundary']['Properties']['PolicyDocument']['Statement']
            self.assertIn({'Effect':'Deny','Action':'secretsmanager:*','Resource':'*'},policy)
            allowed=[s for s in policy if s['Effect']=='Allow']
            self.assertFalse(any('iam:' in str(s) or 'secretsmanager:' in str(s) for s in allowed))

    def test_broker_decrypt_is_bound_to_service_and_exact_secret_context(self):
        statements=template()['Resources']['ReadBrokerBoundary']['Properties']['PolicyDocument']['Statement']
        decrypt=next(s for s in statements if s['Action']=='kms:Decrypt')
        self.assertEqual(decrypt['Condition']['StringEquals']['kms:EncryptionContext:SecretARN'],{'Ref':'AppSecret'})
        self.assertIn('kms:ViaService',decrypt['Condition']['StringEquals'])

    def test_model_and_aws_read_have_no_kms_grant(self):
        for name in ('Model','AwsRead'):
            statements=template()['Resources'][name+'Boundary']['Properties']['PolicyDocument']['Statement']
            self.assertFalse(any(s['Effect']=='Allow' and s['Action']=='kms:Decrypt' for s in statements))
