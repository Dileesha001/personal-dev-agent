"""T42 reviewed template variants; T40/T41 generators retain their dated scope."""
import copy
import json
from pathlib import Path
from . import connectors, live_model as live

READER = 'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-github-reader'
ROLE = 'arn:aws:iam::145305170734:role/personal-dev-agent/personal-dev-agent-github-read-broker'
LOG = 'arn:aws:logs:ap-southeast-2:145305170734:log-group:/aws/lambda/personal-dev-agent-github-reader:*'


def connectors_template():
    doc = connectors.template()
    policy = doc['Resources']['ReadBrokerBoundary']['Properties']['PolicyDocument']
    policy['Statement'] = [s for s in policy['Statement'] if 'NotAction' not in s]
    policy['Statement'].extend([live.authority(['dynamodb:GetItem']), live.operational_read(),
        {'Effect': 'Allow', 'Action': ['logs:CreateLogStream', 'logs:PutLogEvents'], 'Resource': LOG}])
    actions = []
    for statement in policy['Statement']:
        action = statement['Action']
        actions.extend(action if isinstance(action, list) else [action])
    policy['Statement'].append({'Effect': 'Deny', 'NotAction': sorted(set(actions)), 'Resource': '*'})
    doc['Parameters'] = {'RuntimeTable': {'Type': 'String', 'AllowedPattern': 'personal-dev-agent-login-State-[A-Za-z0-9]+'}}
    doc['Resources']['ReadBrokerRole']['Properties']['Policies'][0]['PolicyDocument'] = copy.deepcopy(policy)
    for key in ('ReadBrokerBoundary', 'ReadBrokerRole'):
        doc['Resources'][key]['Metadata']['com.aws.cloudformation.Context'] = {
            'why': 'Read broker verifies claimed immutable job selection, observes admission and reads exact sandbox context.',
            'must': ['Only GetItem on live authority and operational control; no mutation or inference',
                     'Pinned existing signing secret; no App permission or repository selection expansion']}
    doc['Description'] = 'T42 existing credential boundary with read-only job/control access and exact reader logs; secret and other roles preserved.'
    return doc


def reader_template():
    doc = live.base('T42 private published GitHub context reader using existing bounded read-broker role; never enables admission.')
    doc['Parameters'].pop('RuntimeTable')
    live.add(doc, 'ReaderLogs', 'AWS::Logs::LogGroup', {'LogGroupName': '/aws/lambda/personal-dev-agent-github-reader',
        'RetentionInDays': 7}, 'Metadata/errors only; never log repository content, tokens or signing material.', True)
    live.add(doc, 'Reader', 'AWS::Lambda::Function', {'FunctionName': 'personal-dev-agent-github-reader',
        'Runtime': 'python3.14', 'Handler': 'personal_dev_agent.live.hosted_runtime.github_reader_handler',
        'Role': ROLE, 'Timeout': 120, 'MemorySize': 256, 'ReservedConcurrentExecutions': 1,
        'Code': {'S3Bucket': live.ref('CodeBucket'), 'S3Key': live.ref('CodeKey'), 'S3ObjectVersion': live.ref('CodeVersion')}},
        'Private reference-only reader. Existing broker verifies key identity and mints/revokes sandbox read token.')
    live.add(doc, 'ReaderVersion', 'AWS::Lambda::Version', {'FunctionName': live.ref('Reader'),
        'CodeSha256': live.ref('CodeSha256')}, 'Model stage invokes only the reviewed published version.')
    doc['Outputs']['ReaderVersionArn'] = {'Condition': 'AgentEnvironment', 'Value': live.ref('ReaderVersion')}
    return doc


def model_template():
    doc = live.model_template()
    doc['Parameters']['ReaderVersionArn'] = {'Type': 'String', 'AllowedPattern': READER + ':[1-9][0-9]*'}
    statement = {'Effect': 'Allow', 'Action': 'lambda:InvokeFunction', 'Resource': live.ref('ReaderVersionArn')}
    policy = doc['Resources']['ModelBoundary']['Properties']['PolicyDocument']
    policy['Statement'].append(statement)
    doc['Resources']['ModelRole']['Properties']['Policies'][0]['PolicyDocument'] = copy.deepcopy(policy)
    doc['Resources']['Model']['Properties']['Timeout'] = 240
    for name in ('ModelBoundary', 'ModelRole', 'Model'):
        doc['Resources'][name]['Metadata']['com.aws.cloudformation.Context'] = {
            'why': 'Bounded advisory model may invoke one pinned reader for the saved owner-selected context.',
            'must': ['No signing-secret, IAM, role chaining or publication permission',
                     'Shared single-use provider admission remains authoritative; no automatic tool loop']}
    doc['Description'] = 'T42 model stage with one exact published reader invocation; retained authority and queue unchanged.'
    return doc


FACTORIES = {'connectors': connectors_template, 'reader': reader_template,
             'model': model_template, 'controller': live.controller_template,
             'application': live.live_application_template}


if __name__ == '__main__':
    for name, factory in FACTORIES.items():
        Path('deployment/t42-' + name + '.json').write_text(json.dumps(factory(), indent=2) + '\n', encoding='utf-8')
