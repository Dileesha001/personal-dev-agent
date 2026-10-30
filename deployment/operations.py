"""Generate scoped scheduled operations and alarms for deployed agent resources."""
import json
from pathlib import Path


def template():
    ref = lambda name: {"Ref": name}
    sub = lambda value: {"Fn::Sub": value}
    attr = lambda name, field: {"Fn::GetAtt": [name, field]}
    resources = {}

    def add(name, kind, properties, why, retain=False):
        resources[name] = {"Type": kind, "Condition": "AgentEnvironment", "Properties": properties,
            "Metadata": {"com.aws.cloudformation.Context": {"why": why, "mutable": "review-required",
                "must": ["Only reviewed agent resources; never enable execution or delete owner data"]}}}
        if retain:
            resources[name].update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")

    add("Logs", "AWS::Logs::LogGroup", {"LogGroupName": sub("/aws/lambda/${AWS::StackName}-guard"),
        "RetentionInDays": 7}, "Redacted control decisions and resource/action receipts.", True)
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": attr("Logs", "Arn")},
        {"Effect": "Allow", "Action": "sts:GetCallerIdentity", "Resource": "*"},
        {"Effect": "Allow", "Action": "freetier:GetAccountPlanState", "Resource": "*",
         "Condition": {"StringEquals": {"aws:RequestedRegion": "us-east-1"}}},
        {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"],
         "Resource": sub("arn:aws:dynamodb:${AWS::Region}:${AWS::AccountId}:table/${StateTable}"),
         "Condition": {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["control#runtime"]}, "Null": {"dynamodb:LeadingKeys": "false"}}},
        {"Effect": "Allow", "Action": ["lambda:ListTags", "lambda:PutFunctionConcurrency", "lambda:GetFunctionConcurrency"],
         "Resource": [ref("ApiFunctionArn"), ref("ConsumerFunctionArn")]},
        {"Effect": "Allow", "Action": "ec2:DescribeInstances", "Resource": "*", "Condition": {"StringEquals": {"aws:RequestedRegion": "ap-southeast-2"}}},
        {"Effect": "Allow", "Action": "ec2:TerminateInstances", "Resource": sub("arn:aws:ec2:${AWS::Region}:${AWS::AccountId}:instance/*"),
         "Condition": {"StringEquals": {"ec2:ResourceTag/AgentStackId": ref("WorkerStackId"), "aws:RequestedRegion": "ap-southeast-2"},
                       "Null": {"ec2:ResourceTag/AgentJobId": "false"}}},
        {"Effect": "Allow", "Action": "sns:Publish", "Resource": ref("AlertTopicArn")}
    ]}
    add("Boundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": policy}, "No launch, IAM, model, artifact-data or general account mutation permissions.")
    add("Role", "AWS::IAM::Role", {"AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": {"Service": "lambda.amazonaws.com"}}]},
        "PermissionsBoundary": ref("Boundary"), "Policies": [{"PolicyName": "OperationalControls", "PolicyDocument": policy}]},
        "Dedicated guard identity; cannot write conversation/job partitions or enable model access.")
    add("Guard", "AWS::Lambda::Function", {"FunctionName": sub("${AWS::StackName}-guard"), "Runtime": "python3.14",
        "Handler": "personal_dev_agent.live.operations.handler", "Role": attr("Role", "Arn"), "Timeout": 120, "MemorySize": 256,
        "ReservedConcurrentExecutions": 1,
        "Code": {"S3Bucket": ref("CodeBucket"), "S3Key": ref("CodeKey"), "S3ObjectVersion": ref("CodeVersion")},
        "Environment": {"Variables": {"STATE_TABLE": ref("StateTable"), "APPLICATION_STACK_ID": ref("ApplicationStackId"),
            "WORKER_STACK_ID": ref("WorkerStackId"), "WORKER_TEMPLATE_ID": ref("WorkerTemplateId"), "ALERT_TOPIC_ARN": ref("AlertTopicArn"),
            "FUNCTION_ARNS_JSON": sub('["${ApiFunctionArn}","${ConsumerFunctionArn}"]')}}},
        "Check current funding, refresh existing admission, or disable exact owned controllers and workers.")
    add("GuardInvocation", "AWS::Lambda::EventInvokeConfig", {"FunctionName": ref("Guard"), "Qualifier": "$LATEST",
        "MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60}, "Bound queued control events; the next periodic check is the recovery path.")
    for name, schedule, operation in (("Periodic", "rate(1 minute)", "check"), ("Expiry", "cron(43 20 13 4 ? 2027)", "expiry")):
        add(name, "AWS::Events::Rule", {"ScheduleExpression": schedule, "State": "ENABLED",
            "Targets": [{"Id": "Guard", "Arn": attr("Guard", "Arn"), "Input": json.dumps({"operation": operation}),
                "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60}}]},
            "Minute funding checks and a fixed expiry stop thirty seconds before the hard deadline.")
        add(name + "Permission", "AWS::Lambda::Permission", {"FunctionName": ref("Guard"), "Action": "lambda:InvokeFunction",
            "Principal": "events.amazonaws.com", "SourceAccount": ref("AWS::AccountId"), "SourceArn": attr(name, "Arn")},
            "Only this account's exact scheduled rule may invoke the guard through EventBridge.")
    def alarm(name, namespace, metric, dimension, value, statistic="Sum"):
        add(name, "AWS::CloudWatch::Alarm", {"Namespace": namespace, "MetricName": metric, "Statistic": statistic,
            "Period": 60, "EvaluationPeriods": 1, "Threshold": 1, "ComparisonOperator": "GreaterThanOrEqualToThreshold",
            "TreatMissingData": "notBreaching", "Dimensions": [{"Name": dimension, "Value": value}],
            "AlarmActions": [ref("AlertTopicArn")]}, "Owner notification for observed failures; missing idle metrics do not alarm.")
    alarm("ApiFailures", "AWS/ApiGateway", "5xx", "ApiId", ref("ApiId"))
    alarm("ConsumerFailures", "AWS/Lambda", "Errors", "FunctionName", {"Fn::Select": [6, {"Fn::Split": [":", ref("ConsumerFunctionArn")]}]})
    alarm("GuardFailures", "AWS/Lambda", "Errors", "FunctionName", ref("Guard"))
    alarm("DeadLetters", "AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", ref("DeadLetterQueueName"), "Maximum")
    add("AlarmTopicPolicy", "AWS::SNS::TopicPolicy", {"Topics": [ref("AlertTopicArn")], "PolicyDocument": {
        "Version": "2012-10-17", "Statement": [
            {"Sid": "OwnerTopicAdministration", "Effect": "Allow", "Principal": {"AWS": sub("arn:aws:iam::${AWS::AccountId}:root")},
             "Action": ["SNS:GetTopicAttributes", "SNS:SetTopicAttributes", "SNS:AddPermission", "SNS:RemovePermission",
                        "SNS:DeleteTopic", "SNS:Subscribe", "SNS:ListSubscriptionsByTopic", "SNS:Publish"], "Resource": ref("AlertTopicArn")},
            {"Sid": "OwnedCloudWatchAlarms", "Effect": "Allow", "Principal": {"Service": "cloudwatch.amazonaws.com"}, "Action": "SNS:Publish", "Resource": ref("AlertTopicArn"),
             "Condition": {"StringEquals": {"aws:SourceAccount": ref("AWS::AccountId")},
                "ArnEquals": {"aws:SourceArn": [attr(name, "Arn") for name in ("ApiFailures", "ConsumerFailures", "GuardFailures", "DeadLetters")]}}}]}},
        "Only the four owned alarms may publish as CloudWatch; existing owner IAM delegation remains.")
    parameters = {"ApplicationStackId": r"arn:aws:cloudformation:ap-southeast-2:145305170734:stack/[A-Za-z0-9-]+/[A-Za-z0-9-]+",
        "WorkerStackId": r"arn:aws:cloudformation:ap-southeast-2:145305170734:stack/[A-Za-z0-9-]+/[A-Za-z0-9-]+",
        "WorkerTemplateId": "lt-[a-f0-9]{8,32}", "StateTable": "[A-Za-z0-9_.-]{3,255}", "ApiId": "[a-z0-9]{1,32}",
        "ApiFunctionArn": "arn:aws:lambda:ap-southeast-2:145305170734:function:[A-Za-z0-9_-]+",
        "ConsumerFunctionArn": "arn:aws:lambda:ap-southeast-2:145305170734:function:[A-Za-z0-9_-]+",
        "DeadLetterQueueName": "[A-Za-z0-9_-]{1,80}", "AlertTopicArn": "arn:aws:sns:ap-southeast-2:145305170734:[A-Za-z0-9_-]+",
        "CodeBucket": "[a-z0-9.-]{3,63}", "CodeKey": r"runtime/[a-f0-9]{64}\.zip", "CodeVersion": "[A-Za-z0-9_./+=-]{1,1024}"}
    return {"AWSTemplateFormatVersion": "2010-09-09", "Description": "Scoped funding/expiry/emergency controls and operational failure alerts.",
        "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
        "Parameters": {name: {"Type": "String", "AllowedPattern": pattern} for name, pattern in parameters.items()},
        "Conditions": {"AgentEnvironment": {"Fn::And": [{"Fn::Equals": [ref("AWS::AccountId"), "145305170734"]},
            {"Fn::Equals": [ref("AWS::Region"), "ap-southeast-2"]}]}}, "Resources": resources,
        "Outputs": {name: {"Condition": "AgentEnvironment", "Value": value} for name, value in {
            "GuardFunction": ref("Guard"), "PeriodicRule": ref("Periodic"), "ExpiryRule": ref("Expiry"),
            "ApiAlarm": ref("ApiFailures"), "ConsumerAlarm": ref("ConsumerFailures"), "GuardAlarm": ref("GuardFailures"),
            "DeadLetterAlarm": ref("DeadLetters")}.items()}}


if __name__ == "__main__":
    Path(__file__).with_suffix(".json").write_text(json.dumps(template(), indent=2) + "\n", encoding="utf-8")
