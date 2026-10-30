"""Extend the deployed login stack with bounded offline saved browser jobs."""
import copy
import json
from pathlib import Path

from deployment.login import template as login_template


def template():
    doc = login_template()
    ref = lambda name: {"Ref": name}
    attr = lambda name, field: {"Fn::GetAtt": [name, field]}
    sub = lambda value: {"Fn::Sub": value}
    resources = doc["Resources"]

    def add(name, kind, properties, why, retain=False):
        resources[name] = {"Type": kind, "Condition": "AgentEnvironment", "Properties": properties,
            "Metadata": {"com.aws.cloudformation.Context": {"why": why,
                "must": ["Agent account only; offline browser jobs only"], "mutable": "review-required"}}}
        if retain:
            resources[name].update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")

    doc["Parameters"].update({"CodeBucket": {"Type": "String", "AllowedPattern": "[a-z0-9.-]{3,63}"},
        "CodeKey": {"Type": "String", "AllowedPattern": "runtime/[a-f0-9]{64}\\.zip"},
        "CodeVersion": {"Type": "String", "MinLength": 1}})
    add("State", "AWS::DynamoDB::Table", {"BillingMode": "PAY_PER_REQUEST",
        "AttributeDefinitions": [{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
        "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
        "SSESpecification": {"SSEEnabled": True}}, "Versioned owner snapshots with conditional commit.", True)
    add("FailedJobs", "AWS::SQS::Queue", {"SqsManagedSseEnabled": True, "MessageRetentionPeriod": 1209600},
        "Failed references are retained as evidence, never automatic write authorization.", True)
    add("Jobs", "AWS::SQS::Queue", {"SqsManagedSseEnabled": True, "MessageRetentionPeriod": 86400,
        "VisibilityTimeout": 1800, "RedrivePolicy": {"deadLetterTargetArn": attr("FailedJobs", "Arn"), "maxReceiveCount": 2}},
        "Reference-only delivery; durable claim prevents replay.", True)
    add("ConsumerLogs", "AWS::Logs::LogGroup", {"LogGroupName": sub("/aws/lambda/${AWS::StackName}-jobs"),
        "RetentionInDays": 7}, "Bounded consumer runtime logs.", True)
    common = [{"Sid": "ReadOwnerStateAndAdmission", "Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": attr("State", "Arn"),
        "Condition": {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": [sub("owner#${OwnerSubject}"), "control#runtime"]}, "Null": {"dynamodb:LeadingKeys": "false"}}},
        {"Sid": "WriteOwnerState", "Effect": "Allow", "Action": "dynamodb:PutItem", "Resource": attr("State", "Arn"),
         "Condition": {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": [sub("owner#${OwnerSubject}")]}, "Null": {"dynamodb:LeadingKeys": "false"}}},
        {"Effect": "Allow", "Action": "sts:GetCallerIdentity", "Resource": "*"}]
    api_statements = copy.deepcopy(resources["Boundary"]["Properties"]["PolicyDocument"]["Statement"])
    api_statements.extend(common + [{"Effect": "Allow", "Action": "sqs:SendMessage", "Resource": attr("Jobs", "Arn")}])
    api_policy = {"Version": "2012-10-17", "Statement": api_statements}
    resources["Boundary"]["Properties"]["PolicyDocument"] = api_policy
    resources["Role"]["Properties"]["Policies"] = [{"PolicyName": "OfflineApi", "PolicyDocument": api_policy}]
    consumer_policy = {"Version": "2012-10-17", "Statement": common + [
        {"Effect": "Allow", "Action": ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"], "Resource": attr("Jobs", "Arn")},
        {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": attr("ConsumerLogs", "Arn")}]}
    add("ConsumerBoundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": consumer_policy}, "Exact state/queue/log permissions only.")
    add("ConsumerRole", "AWS::IAM::Role", {"AssumeRolePolicyDocument": copy.deepcopy(resources["Role"]["Properties"]["AssumeRolePolicyDocument"]),
        "PermissionsBoundary": ref("ConsumerBoundary"), "Policies": [{"PolicyName": "OfflineConsumer", "PolicyDocument": consumer_policy}]},
        "No provider, repository publication or cloud worker credentials.")
    environment = {"AGENT_OWNER_SUBJECT": ref("OwnerSubject"), "AGENT_OWNER_ISSUER": sub("https://cognito-idp.${AWS::Region}.amazonaws.com/${OwnerPool}"),
        "AGENT_OWNER_CLIENT_ID": ref("Client"), "AGENT_GATEWAY_ID": ref("Api"),
        "AGENT_PUBLIC_ORIGIN": sub("https://${Distribution.DomainName}"), "AGENT_STATE_TABLE": ref("State"),
        "AGENT_QUEUE_URL": ref("Jobs"), "AGENT_QUEUE_ARN": attr("Jobs", "Arn")}
    code = {"S3Bucket": ref("CodeBucket"), "S3Key": ref("CodeKey"), "S3ObjectVersion": ref("CodeVersion")}
    session = resources["Session"]["Properties"]
    session.update(Runtime="python3.14", Handler="personal_dev_agent.web.cloud_runtime.api_handler", Code=code,
                   Environment={"Variables": environment}, Timeout=25, MemorySize=256,
                   Tags=[{"Key": "AgentStackId", "Value": ref("AWS::StackId")}])
    add("Consumer", "AWS::Lambda::Function", {"FunctionName": sub("${AWS::StackName}-jobs"), "Runtime": "python3.14",
        "Handler": "personal_dev_agent.web.cloud_runtime.queue_handler", "Role": attr("ConsumerRole", "Arn"),
        "Code": code, "Environment": {"Variables": environment}, "Timeout": 300, "MemorySize": 256,
        "Tags": [{"Key": "AgentStackId", "Value": ref("AWS::StackId")}]},
        "Run accepted offline jobs during the SQS invocation, never after the API response.")
    add("Delivery", "AWS::Lambda::EventSourceMapping", {"FunctionName": ref("Consumer"), "EventSourceArn": attr("Jobs", "Arn"),
        "BatchSize": 1, "FunctionResponseTypes": ["ReportBatchItemFailures"], "ScalingConfig": {"MaximumConcurrency": 2}},
        "Bound concurrent consumers and rely on atomic state claims for duplicate delivery.")
    add("ApiRoute", "AWS::ApiGatewayV2::Route", {"ApiId": ref("Api"), "RouteKey": "ANY /api/{proxy+}",
        "AuthorizationType": "JWT", "AuthorizerId": ref("Authorizer"), "AuthorizationScopes": ["openid"],
        "Target": sub("integrations/${Integration}")}, "All browser routes reuse owner authentication and existing application validation.")
    add("InvokeApi", "AWS::Lambda::Permission", {"FunctionName": ref("Session"), "Action": "lambda:InvokeFunction",
        "Principal": "apigateway.amazonaws.com", "SourceAccount": ref("AWS::AccountId"),
        "SourceArn": sub("arn:aws:execute-api:${AWS::Region}:${AWS::AccountId}:${Api}/*/*/api/*")}, "Only this authenticated API can invoke browser routes.")
    resources["Distribution"]["Properties"]["DistributionConfig"]["CacheBehaviors"][0]["AllowedMethods"] = ["GET", "HEAD", "OPTIONS", "PUT", "PATCH", "POST", "DELETE"]
    for name, value in {"StateTable": ref("State"), "QueueUrl": ref("Jobs"), "QueueArn": attr("Jobs", "Arn")}.items():
        doc["Outputs"][name] = {"Condition": "AgentEnvironment", "Value": value}
    add("ApiAccessLogs", "AWS::Logs::LogGroup", {"RetentionInDays": 7},
        "Redacted gateway request ID/route/status telemetry; no tokens, bodies or source IPs.", True)
    resources["Stage"]["Properties"]["AccessLogSettings"] = {"DestinationArn": attr("ApiAccessLogs", "Arn"),
        "Format": '{"request_id":"$context.requestId","route":"$context.routeKey","status":"$context.status"}'}
    doc["Description"] = "Owner-only saved offline browser jobs with durable state and bounded queue execution."
    return doc


if __name__ == "__main__":
    Path(__file__).with_suffix(".json").write_text(json.dumps(template(), indent=2) + "\n", encoding="utf-8")
