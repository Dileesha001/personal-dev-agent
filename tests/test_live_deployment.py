import json
import unittest
from unittest.mock import Mock, patch

from deployment.live_model import model_template, controller_template, live_application_template, MODEL
from personal_dev_agent.live import hosted_runtime
from tests import test_hosted_model_jobs as jobs_tests


class LiveDeploymentTests(unittest.TestCase):
    def test_retained_authority_has_no_ttl_and_roles_are_bounded(self):
        for doc in (model_template(), controller_template(), live_application_template()):
            self.assertEqual(doc['Metadata']['AWSToolsMetrics']['AWSAgentToolkit'], 'aws-cloudformation@3')
            for resource in doc['Resources'].values():
                self.assertEqual(resource['Condition'], 'AgentEnvironment')
                if resource['Type'] == 'AWS::IAM::Role':
                    self.assertIn('PermissionsBoundary', resource['Properties'])
        table = model_template()['Resources']['Authority']
        self.assertEqual(table['DeletionPolicy'], 'Retain')
        self.assertNotIn('TimeToLiveSpecification', table['Properties'])

    def test_only_model_role_can_invoke_bedrock_and_only_one_model(self):
        statement = model_template()['Resources']['ModelBoundary']['Properties']['PolicyDocument']['Statement']
        allowed = [s for s in statement if s['Effect'] == 'Allow' and s['Action'] == 'bedrock:InvokeModel']
        self.assertEqual(allowed[0]['Resource'], MODEL)
        for doc, roles in ((controller_template(), ('ControllerBoundary', 'StarterBoundary')),
                           (live_application_template(), ('Boundary', 'ConsumerBoundary'))):
            for name in roles:
                for item in doc['Resources'][name]['Properties']['PolicyDocument']['Statement']:
                    if item['Effect'] == 'Allow':
                        self.assertNotIn('bedrock:', str(item))
                        self.assertNotIn('secretsmanager:', str(item))

    def test_durable_coordinator_and_stage_use_published_version_bindings(self):
        doc = controller_template()
        self.assertEqual(doc['Resources']['Controller']['Properties']['DurableConfig']['ExecutionTimeout'], 300)
        self.assertEqual(doc['Resources']['Starter']['Properties']['Environment']['Variables']
                         ['T41_COORDINATOR_VERSION_ARN'], {'Ref': 'ControllerVersion'})
        self.assertEqual(doc['Resources']['ControllerVersion']['Properties']['CodeSha256'], {'Ref': 'CodeSha256'})
        self.assertNotIn('Environment', model_template()['Resources']['Model']['Properties'])

    def test_coordinator_sends_only_reference_to_pinned_stage(self):
        context = Mock()
        reference = {'job_id': 'a' * 64, 'phase': 'model', 'sequence': 1}
        arn = 'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-live-model:7'
        with patch.object(hosted_runtime, 'configuration', return_value={'model_version_arn': arn}):
            hosted_runtime.coordinate(reference, context)
        context.invoke.assert_called_once_with(function_name=arn, payload=reference, name='model-stage')

    def test_starter_records_permanent_intent_before_one_durable_start(self):
        fixture = jobs_tests.HostedModelJobTests()
        fixture.setUp()
        job = fixture.submit()
        queue = 'arn:aws:sqs:ap-southeast-2:145305170734:personal-dev-agent-live-jobs'
        config = {'queue_arn': queue, 'coordinator_version_arn':
            'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-live-controller:4'}
        client = Mock()
        def invoke(**kwargs):
            from botocore.validate import validate_parameters
            import botocore.session
            validate_parameters(kwargs, botocore.session.get_session().get_service_model('lambda')
                                .operation_model('Invoke').input_shape)
            self.assertEqual(fixture.fixture.records.get('start#' + job['id'])['state'], 'dispatch_intent')
            return {'StatusCode': 202}
        client.invoke.side_effect = invoke
        event = {'Records': [{'eventSource': 'aws:sqs', 'eventSourceARN': queue,
                              'body': json.dumps(fixture.reference())}]}
        with patch.object(hosted_runtime, 'configuration', return_value=config), patch.object(
                hosted_runtime, 'model_jobs', return_value=fixture.service), patch.object(
                hosted_runtime, 'session_client', return_value=(None, client)):
            hosted_runtime.starter_handler(event, None)
            hosted_runtime.starter_handler(event, None)
        client.invoke.assert_called_once()
