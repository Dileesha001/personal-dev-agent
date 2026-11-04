"""Generate the scoped T41 model and durable-delivery stacks."""
import copy
import json
from pathlib import Path

from deployment.application import template as application_template

ref = lambda name: {'Ref': name}
sub = lambda value: {'Fn::Sub': value}
attr = lambda name, field: {'Fn::GetAtt': [name, field]}
MODEL = 'arn:aws:bedrock:ap-southeast-2::foundation-model/qwen.qwen3-coder-30b-a3b-v1:0'
TABLE = 'arn:aws:dynamodb:ap-southeast-2:145305170734:table/personal-dev-agent-live-control'


def base(description):
    return {'AWSTemplateFormatVersion': '2010-09-09', 'Description': description,
        'Metadata': {'AWSToolsMetrics': {'AWSAgentToolkit': 'aws-cloudformation@3'}},
        'Parameters': {'CodeBucket': {'Type': 'String', 'AllowedPattern': 'personal-dev-agent-artifacts-runtimepackages-[a-z0-9]+'}, 'CodeKey': {'Type': 'String',
            'AllowedPattern': 'runtime/[a-f0-9]{64}\\.zip'}, 'CodeVersion': {'Type': 'String'},
            'CodeSha256': {'Type': 'String', 'AllowedPattern': '[A-Za-z0-9+/]{43}='},
            'RuntimeTable': {'Type': 'String', 'AllowedPattern': 'personal-dev-agent-login-State-[A-Za-z0-9]+'}},
        'Conditions': {'AgentEnvironment': {'Fn::And': [
            {'Fn::Equals': [ref('AWS::AccountId'), '145305170734']},
            {'Fn::Equals': [ref('AWS::Region'), 'ap-southeast-2']}]}}, 'Resources': {}, 'Outputs': {}}


def add(doc, name, kind, properties, why, retain=False):
    doc['Resources'][name] = {'Type': kind, 'Condition': 'AgentEnvironment', 'Properties': properties,
        'Metadata': {'com.aws.cloudformation.Context': {'why': why,
            'must': ['Agent account and Sydney only', 'Mock default; explicit funded text stage only',
                     'No signing keys, generated-code execution or repository publication'], 'mutable': 'review-required'}}}
    if retain:
        doc['Resources'][name].update(DeletionPolicy='Retain', UpdateReplacePolicy='Retain')


def authority(actions):
    return {'Effect': 'Allow', 'Action': actions, 'Resource': TABLE,
        'Condition': {'ForAllValues:StringEquals': {'dynamodb:LeadingKeys': ['live#v1']},
                      'Null': {'dynamodb:LeadingKeys': 'false'}}}


def operational_read():
    return {'Effect': 'Allow', 'Action': 'dynamodb:GetItem',
        'Resource': sub('arn:aws:dynamodb:${AWS::Region}:${AWS::AccountId}:table/${RuntimeTable}'),
        'Condition': {'ForAllValues:StringEquals': {'dynamodb:LeadingKeys': ['control#runtime']},
                      'Null': {'dynamodb:LeadingKeys': 'false'}}}


def role(doc, name, statements, log):
    policy = {'Version': '2012-10-17', 'Statement': statements + [
        {'Effect': 'Allow', 'Action': 'sts:GetCallerIdentity', 'Resource': '*'},
        {'Effect': 'Allow', 'Action': ['logs:CreateLogStream', 'logs:PutLogEvents'], 'Resource': attr(log, 'Arn')},
        {'Effect': 'Deny', 'Action': ['secretsmanager:*', 'iam:*', 'sts:AssumeRole'], 'Resource': '*'}]}
    add(doc, name + 'Boundary', 'AWS::IAM::ManagedPolicy', {'PolicyDocument': policy},
        'Purpose ceiling matches identity policy; no role chaining or secret access.')
    add(doc, name + 'Role', 'AWS::IAM::Role', {'RoleName': 'personal-dev-agent-live-' + name.lower(),
        'Path': '/personal-dev-agent/', 'PermissionsBoundary': ref(name + 'Boundary'),
        'AssumeRolePolicyDocument': {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow',
            'Principal': {'Service': 'lambda.amazonaws.com'}, 'Action': 'sts:AssumeRole'}]},
        'Policies': [{'PolicyName': 'ExactStage', 'PolicyDocument': policy}]},
        'Dedicated Lambda-only execution identity; generated code never obtains its credentials.')


def function(doc, name, role_name, handler, timeout, memory):
    add(doc, name, 'AWS::Lambda::Function', {'FunctionName': 'personal-dev-agent-live-' + name.lower(),
        'Runtime': 'python3.14', 'Handler': 'personal_dev_agent.live.hosted_runtime.' + handler,
        'Role': attr(role_name + 'Role', 'Arn'), 'Timeout': timeout, 'MemorySize': memory,
        'ReservedConcurrentExecutions': 1,
        'Code': {'S3Bucket': ref('CodeBucket'), 'S3Key': ref('CodeKey'), 'S3ObjectVersion': ref('CodeVersion')},
        'Tags': [{'Key': 'AgentStackId', 'Value': ref('AWS::StackId')}]},
        'Immutable versioned source/config, bounded runtime and one concurrent invocation.')


def model_template():
    doc = base('T41 retained live authority, reference queue and isolated text-only model stage; no automatic admission.')
    add(doc, 'Authority', 'AWS::DynamoDB::Table', {'TableName': 'personal-dev-agent-live-control',
        'BillingMode': 'PAY_PER_REQUEST', 'AttributeDefinitions': [
            {'AttributeName': 'pk', 'AttributeType': 'S'}, {'AttributeName': 'sk', 'AttributeType': 'S'}],
        'KeySchema': [{'AttributeName': 'pk', 'KeyType': 'HASH'}, {'AttributeName': 'sk', 'KeyType': 'RANGE'}],
        'SSESpecification': {'SSEEnabled': True}, 'StreamSpecification': {'StreamViewType': 'NEW_IMAGE'}},
        'Never restore quotas or permits from conversation backups; stream filters deliver outbox references only; no TTL.', True)
    add(doc, 'Failed', 'AWS::SQS::Queue', {'SqsManagedSseEnabled': True, 'MessageRetentionPeriod': 1209600},
        'Retain failed references; delivery alone grants no inference authority.', True)
    add(doc, 'Jobs', 'AWS::SQS::Queue', {'QueueName': 'personal-dev-agent-live-jobs',
        'SqsManagedSseEnabled': True, 'VisibilityTimeout': 180, 'MessageRetentionPeriod': 86400,
        'RedrivePolicy': {'deadLetterTargetArn': attr('Failed', 'Arn'), 'maxReceiveCount': 2}},
        'Reference-only model delivery; outbox remains in the authority table.', True)
    add(doc, 'ModelLogs', 'AWS::Logs::LogGroup', {'LogGroupName': '/aws/lambda/personal-dev-agent-live-model',
        'RetentionInDays': 7}, 'Runtime metadata only; never log prompts, results or credentials.', True)
    role(doc, 'Model', [authority(['dynamodb:GetItem', 'dynamodb:PutItem']), operational_read(),
        {'Effect': 'Allow', 'Action': 'bedrock:InvokeModel', 'Resource': MODEL,
         'Condition': {'StringEquals': {'aws:RequestedRegion': 'ap-southeast-2'}}}], 'ModelLogs')
    function(doc, 'Model', 'Model', 'model_handler', 90, 512)
    add(doc, 'ModelVersion', 'AWS::Lambda::Version', {'FunctionName': ref('Model'),
        'CodeSha256': ref('CodeSha256')}, 'Coordinator invokes the exact published model version.')
    add(doc, 'RelayLogs', 'AWS::Logs::LogGroup', {'LogGroupName': '/aws/lambda/personal-dev-agent-live-relay',
        'RetentionInDays': 7}, 'Reference-delivery metadata only; no prompt or response logging.', True)
    role(doc, 'Relay', [
        {'Effect': 'Allow', 'Action': ['dynamodb:DescribeStream', 'dynamodb:GetShardIterator', 'dynamodb:GetRecords'],
         'Resource': attr('Authority', 'StreamArn')},
        {'Effect': 'Allow', 'Action': 'dynamodb:ListStreams', 'Resource': '*',
         'Condition': {'StringEquals': {'aws:RequestedRegion': 'ap-southeast-2'}}},
        {'Effect': 'Allow', 'Action': 'sqs:SendMessage', 'Resource': attr('Jobs', 'Arn')}], 'RelayLogs')
    function(doc, 'Relay', 'Relay', 'relay_handler', 30, 256)
    add(doc, 'OutboxDelivery', 'AWS::Lambda::EventSourceMapping', {'FunctionName': ref('Relay'),
        'EventSourceArn': attr('Authority', 'StreamArn'), 'StartingPosition': 'TRIM_HORIZON',
        'BatchSize': 1, 'MaximumRetryAttempts': 2, 'FunctionResponseTypes': ['ReportBatchItemFailures'],
        'FilterCriteria': {'Filters': [{'Pattern': json.dumps({'eventName': ['INSERT'], 'dynamodb': {
            'NewImage': {'pk': {'S': ['live#v1']}, 'sk': {'S': [{'prefix': 'outbox#'}]}}}})}]}},
        'Deliver only committed outbox INSERT records. Original outbox remains for read-only recovery and explicit repair.')
    for name, value in {'ModelVersionArn': ref('ModelVersion'), 'Table': ref('Authority'),
                        'QueueUrl': ref('Jobs'), 'QueueArn': attr('Jobs', 'Arn')}.items():
        doc['Outputs'][name] = {'Condition': 'AgentEnvironment', 'Value': value}
    return doc


def controller_template():
    doc = base('T41 durable coordinator and bounded SQS starter; checkpoint/replay never replaces application permits.')
    doc['Parameters'].update({'ModelVersionArn': {'Type': 'String', 'AllowedPattern':
        'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-live-model:[1-9][0-9]*'},
        'QueueArn': {'Type': 'String', 'AllowedPattern':
        'arn:aws:sqs:ap-southeast-2:145305170734:personal-dev-agent-live-jobs'}})
    for name in ('Controller', 'Starter'):
        add(doc, name + 'Logs', 'AWS::Logs::LogGroup', {
            'LogGroupName': '/aws/lambda/personal-dev-agent-live-' + name.lower(), 'RetentionInDays': 7},
            'Checkpoint references and runtime metadata only; no request/response text.', True)
    role(doc, 'Controller', [
        {'Effect': 'Allow', 'Action': ['lambda:CheckpointDurableExecution', 'lambda:GetDurableExecutionState'],
         'Resource': sub('arn:aws:lambda:${AWS::Region}:${AWS::AccountId}:function:personal-dev-agent-live-controller:*')},
        {'Effect': 'Allow', 'Action': 'lambda:InvokeFunction', 'Resource': ref('ModelVersionArn')}], 'ControllerLogs')
    function(doc, 'Controller', 'Controller', 'coordinator_handler', 60, 256)
    doc['Resources']['Controller']['Properties']['DurableConfig'] = {'ExecutionTimeout': 300, 'RetentionPeriodInDays': 7}
    add(doc, 'ControllerVersion', 'AWS::Lambda::Version', {'FunctionName': ref('Controller'),
        'CodeSha256': ref('CodeSha256')}, 'Only a published coordinator version may start a durable execution.')
    role(doc, 'Starter', [authority(['dynamodb:GetItem', 'dynamodb:PutItem']), operational_read(),
        {'Effect': 'Allow', 'Action': ['sqs:ReceiveMessage', 'sqs:DeleteMessage', 'sqs:GetQueueAttributes'],
         'Resource': ref('QueueArn')},
        {'Effect': 'Allow', 'Action': 'lambda:InvokeFunction', 'Resource': ref('ControllerVersion')},
        {'Effect': 'Allow', 'Action': 'kms:Decrypt',
         'Resource': sub('arn:aws:kms:${AWS::Region}:${AWS::AccountId}:key/*'),
         'Condition': {'StringEquals': {'kms:EncryptionContext:aws:lambda:FunctionArn':
             sub('arn:aws:lambda:${AWS::Region}:${AWS::AccountId}:function:personal-dev-agent-live-starter')}}}], 'StarterLogs')
    function(doc, 'Starter', 'Starter', 'starter_handler', 30, 256)
    doc['Resources']['Starter']['Properties']['Environment'] = {'Variables': {
        'T41_COORDINATOR_VERSION_ARN': ref('ControllerVersion')}}
    add(doc, 'Delivery', 'AWS::Lambda::EventSourceMapping', {'FunctionName': ref('Starter'),
        'EventSourceArn': ref('QueueArn'), 'BatchSize': 1, 'FunctionResponseTypes': ['ReportBatchItemFailures']},
        'One reference per starter invocation; persistent start intent prevents duplicate starts.')
    doc['Outputs']['ControllerVersionArn'] = {'Condition': 'AgentEnvironment', 'Value': ref('ControllerVersion')}
    return doc


def live_application_template():
    doc = application_template()
    statements = doc['Resources']['Boundary']['Properties']['PolicyDocument']['Statement']
    statements.append(authority(['dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:Query']))
    doc['Resources']['Role']['Properties']['Policies'][0]['PolicyDocument'] = copy.deepcopy(
        doc['Resources']['Boundary']['Properties']['PolicyDocument'])
    for name in ('Role', 'Boundary', 'Session'):
        doc['Resources'][name]['Metadata']['com.aws.cloudformation.Context'] = {
            'why': 'Owner API may persist text-job authority and read results; inference stays in the dedicated stage.',
            'must': ['Existing Cognito owner/MFA and mock path retained',
                     'No Bedrock, signing-secret, publication or worker-launch grant to the API']}
    doc['Description'] = 'Owner-only saved mock chat and explicitly funded text jobs; API has no inference or signing-key permission.'
    return doc


if __name__ == '__main__':
    for name, factory in [('live-model', model_template), ('live-controller', controller_template),
                          ('live-application', live_application_template)]:
        Path('deployment/' + name + '.json').write_text(json.dumps(factory(), indent=2) + '\n', encoding='utf-8')
