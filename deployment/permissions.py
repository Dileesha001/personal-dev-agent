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
        statements.extend([
            {"Sid": sid, "Effect": "Allow", "Action": operations, "Resource": resource},
            {"Sid": sid + "OutsideScope", "Effect": "Deny", "Action": operations,
             "NotResource": resource},
        ])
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

    def role(name, service, policy, boundary, why):
        trust = {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}
        if service == "ecs-tasks.amazonaws.com":
            trust["Condition"] = {
                "StringEquals": {"aws:SourceAccount": ref("AWS::AccountId")},
                "ArnLike": {"aws:SourceArn": sub("arn:${AWS::Partition}:ecs:${AWS::Region}:${AWS::AccountId}:*")},
            }
        add(name, "AWS::IAM::Role", {
            "Path": "/personal-dev-agent/", "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": document([trust]),
            "PermissionsBoundary": ref(boundary),
            "Policies": [{"PolicyName": "Capabilities", "PolicyDocument": policy}],
        }, why)

    role("RuntimeRole", "lambda.amazonaws.com", runtime, "RuntimeBoundary",
         "Future API execution only; human setup credentials and PassRole are never available.")
    role("WorkerRole", "ecs-tasks.amazonaws.com", deny_all, "WorkerBoundary",
         "Quarantined worker identity. Future generated-code tasks should omit taskRoleArn entirely.")
    return {"RuntimeRoleArn": attr("RuntimeRole", "Arn"), "WorkerRoleArn": attr("WorkerRole", "Arn")}
