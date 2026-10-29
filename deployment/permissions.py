"""T29 service roles for the offline hosting foundation, with no AWS calls.

These grants describe the planned storage/queue API contract, not SDK calls
in a cloud adapter (that adapter remains unimplemented under T28).
"""


def document(statements):
    return {"Version": "2012-10-17", "Statement": statements}


def scoped_policy(groups):
    """Explicitly deny widening via future identity or resource policies."""
    statements = []
    actions = []
    for sid, operations, resource in groups:
        actions.extend(operations)
        statements.append({"Sid": sid, "Effect": "Allow", "Action": operations, "Resource": resource})
        if resource != "*":
            statements.append({"Sid": sid + "OutsideScope", "Effect": "Deny", "Action": operations,
                               "NotResource": resource})
    statements.append({"Sid": "NoOtherCapabilities", "Effect": "Deny",
                       "NotAction": actions, "Resource": "*"})
    return document(statements)


def add_permissions(add, ref, sub, attr):
    runtime = scoped_policy([
        ("ConversationState", ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
                               "dynamodb:DeleteItem", "dynamodb:Query"], attr("Conversations", "Arn")),
        ("EnqueueReference", ["sqs:SendMessage"], attr("Jobs", "Arn")),
        ("ApiLogs", ["logs:CreateLogStream", "logs:PutLogEvents"],
         sub("${ApiLogs.Arn}")),
    ])
    deny_all = document([{"Sid": "NoAwsCapabilities", "Effect": "Deny", "Action": "*", "Resource": "*"}])
    add("ApiLogs", "AWS::Logs::LogGroup", {
        "LogGroupName": sub("/personal-dev-agent/${AWS::StackName}/api"), "RetentionInDays": 7,
    }, "Only sanitized controller events; no prompts, code, authorization headers or secrets.", retain=True)
    add("RuntimeBoundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": runtime},
        "Exact API capability ceiling; explicitly deny escalation and out-of-scope resources.")
    add("WorkerBoundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": deny_all},
        "Worker code must have no AWS API capabilities, including secrets, model or STS.")

    def role(name, service, policy, boundary, why, *, role_name=None, owner_setup=False):
        trust = {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}
        if service == "ecs-tasks.amazonaws.com":
            trust["Condition"] = {
                "StringEquals": {"aws:SourceAccount": ref("AWS::AccountId")},
                "ArnLike": {"aws:SourceArn": sub("arn:${AWS::Partition}:ecs:${AWS::Region}:${AWS::AccountId}:*")},
            }
        trusts = [trust]
        if owner_setup:
            trusts.append({"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": {
                "AWS": "arn:aws:iam::145305170734:role/managed/AccountFullAccessRole"}})
        properties = {
            "Path": "/personal-dev-agent/", "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": document(trusts),
            "PermissionsBoundary": ref(boundary),
            "Policies": [{"PolicyName": "Capabilities", "PolicyDocument": policy}],
        }
        if role_name is not None:
            properties["RoleName"] = role_name
        add(name, "AWS::IAM::Role", properties, why)

    role("RuntimeRole", "lambda.amazonaws.com", runtime, "RuntimeBoundary",
         "Future API execution only; human setup credentials and PassRole are never available.")
    role("WorkerRole", "ecs-tasks.amazonaws.com", deny_all, "WorkerBoundary",
         "Quarantined worker identity. Future generated-code tasks should omit taskRoleArn entirely.")
    aws_read = scoped_policy([
        ("SelectedStackInventory", ["cloudformation:ListStackResources"],
         sub("arn:${AWS::Partition}:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/${AWS::StackName}/*")),
        ("VerifyIdentity", ["sts:GetCallerIdentity"], "*"),
        ("FundingSnapshot", ["freetier:GetAccountPlanState", "freetier:GetFreeTierUsage"], "*"),
    ])
    aws_read["Statement"].extend([
        {"Sid": "InventoryRegion", "Effect": "Deny", "Action": "cloudformation:ListStackResources",
         "Resource": "*", "Condition": {"StringNotEquals": {"aws:RequestedRegion": "ap-southeast-2"}}},
        {"Sid": "FundingEndpoint", "Effect": "Deny", "Action": "freetier:*", "Resource": "*",
         "Condition": {"StringNotEquals": {"aws:RequestedRegion": "us-east-1"}}},
    ])
    add("AwsReadBoundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": aws_read},
        "Read-only ceiling: this stack inventory plus agent-account Free Tier funding; no Cost Explorer or writes.")
    role("AwsReadRole", "lambda.amazonaws.com", aws_read, "AwsReadBoundary",
         "Separate AWS read controller; owner setup may assume only this scoped identity for the explicit CLI.",
         role_name=sub("${AWS::StackName}-aws-read"), owner_setup=True)
    infra = scoped_policy([
        ("OwnedResourceIdentity", ["cloudformation:DescribeStackResource"],
         sub("arn:${AWS::Partition}:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/${AWS::StackName}/*")),
        ("ApiLogRetention", ["logs:PutRetentionPolicy"], attr("ApiLogs", "Arn")),
        ("LogGroupMetadata", ["logs:DescribeLogGroups"], "*"),
        ("VerifyIdentity", ["sts:GetCallerIdentity"], "*"),
        ("FundingState", ["freetier:GetAccountPlanState"], "*"),
    ])
    infra["Statement"].extend([
        {"Sid": "InfrastructureRegion", "Effect": "Deny", "Action": ["logs:*", "cloudformation:*"],
         "Resource": "*", "Condition": {"StringNotEquals": {"aws:RequestedRegion": "ap-southeast-2"}}},
        {"Sid": "FundingEndpoint", "Effect": "Deny", "Action": "freetier:*", "Resource": "*",
         "Condition": {"StringNotEquals": {"aws:RequestedRegion": "us-east-1"}}},
    ])
    add("InfrastructureBoundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": infra},
        "Only this stack API log retention is mutable; no deployment, deletion, log content, IAM or shell grants.")
    role("InfrastructureRole", "lambda.amazonaws.com", infra, "InfrastructureBoundary",
         "Dedicated approved-retention controller. Application enforces increases only and exact-plan admission.",
         role_name=sub("${AWS::StackName}-infra-review"), owner_setup=True)
    # Predictable role name allows exact STS binding without granting IAM role reads.
    # Infrastructure role suffix further limits future stack names to 51 characters.
    # Caller retains responsibility for binding this role only to the reviewed controller.
    return {"RuntimeRoleArn": attr("RuntimeRole", "Arn"), "WorkerRoleArn": attr("WorkerRole", "Arn"),
            "AwsReadRoleArn": attr("AwsReadRole", "Arn"), "InfrastructureRoleArn": attr("InfrastructureRole", "Arn")}
