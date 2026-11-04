"""T40 credential-only foundation. No functions, invocation or live activation.

Broker actions follow the saved IAM Policy Autopilot baseline; runtime resources
are narrowed to the exact secret and its encryption context. Model and AWS-read
capabilities are the named operation contracts already defined in T20/T30.
"""
import json
import hashlib
from pathlib import Path

ACCOUNT = "145305170734"
REGION = "ap-southeast-2"


def verified_template(path, expected_digest):
    encoded=Path(path).read_bytes()
    if json.loads(encoded)!=template() or hashlib.sha256(encoded).hexdigest()!=expected_digest:
        raise RuntimeError('connector_plan_digest_mismatch')
    return encoded


def template():
    ref = lambda name: {"Ref": name}
    sub = lambda text: {"Fn::Sub": text}
    resources = {}
    def add(name, kind, properties, why, retain=False):
        resources[name] = {"Type":kind,"Condition":"AgentEnvironment","Properties":properties,
            "Metadata":{"com.aws.cloudformation.Context":{"why":why,
                "must":["Pinned agent account and Sydney; hosted chat stays mock", "No setup credentials or automatic activation"],
                "mutable":"review-required"}}}
        if retain:
            resources[name].update(DeletionPolicy="Retain",UpdateReplacePolicy="Retain")
    add("AppSecret","AWS::SecretsManager::Secret",{
        "Name":"personal-dev-agent/connectors/github",
        "Description":"Pinned sandbox GitHub App signing material; trusted brokers only.",
        "GenerateSecretString":{"PasswordLength":40,"ExcludePunctuation":True},
        "Tags":[{"Key":"AgentPurpose","Value":"github-signing-broker"}]},
        "Generated placeholder is intentionally invalid until owner privately bootstraps a reviewed immutable version.",True)
    broker = [
        {"Effect":"Allow","Action":"secretsmanager:GetSecretValue","Resource":ref("AppSecret")},
        {"Effect":"Deny","Action":"secretsmanager:GetSecretValue","NotResource":ref("AppSecret")},
        {"Effect":"Allow","Action":"kms:Decrypt","Resource":sub("arn:aws:kms:${AWS::Region}:${AWS::AccountId}:key/*"),
         "Condition":{"StringEquals":{"kms:ViaService":sub("secretsmanager.${AWS::Region}.amazonaws.com"),
                                      "kms:EncryptionContext:SecretARN":ref("AppSecret")}}},
        {"Effect":"Allow","Action":"sts:GetCallerIdentity","Resource":"*"}]
    model_arn="arn:aws:bedrock:ap-southeast-2::foundation-model/qwen.qwen3-coder-30b-a3b-v1:0"
    model=[{"Effect":"Allow","Action":"bedrock:InvokeModel","Resource":model_arn,
            "Condition":{"StringEquals":{"aws:RequestedRegion":REGION}}},
           {"Effect":"Deny","Action":"bedrock:InvokeModel","NotResource":model_arn},
           {"Effect":"Allow","Action":"sts:GetCallerIdentity","Resource":"*"}]
    read=[{"Effect":"Allow","Action":"cloudformation:ListStackResources",
           "Resource":[sub("arn:aws:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/personal-dev-agent-"+name+"/*")
                       for name in ("login","worker","operations","alerts","artifacts")],
           "Condition":{"StringEquals":{"aws:RequestedRegion":REGION}}},
          {"Effect":"Allow","Action":["freetier:GetAccountPlanState","freetier:GetFreeTierUsage"],"Resource":"*",
           "Condition":{"StringEquals":{"aws:RequestedRegion":"us-east-1"}}},
          {"Effect":"Allow","Action":"sts:GetCallerIdentity","Resource":"*"}]
    for key, name, statements in (
        ("ReadBroker","personal-dev-agent-github-read-broker",broker),
        ("PublishBroker","personal-dev-agent-github-publish-broker",broker),
        ("Model","personal-dev-agent-hosted-model",model),
        ("AwsRead","personal-dev-agent-hosted-aws-read",read)):
        statements=json.loads(json.dumps(statements))
        actions=[]
        for statement in statements:
            action=statement["Action"]
            actions.extend(action if isinstance(action,list) else [action])
        statements.append({"Effect":"Deny","NotAction":sorted(set(actions)),"Resource":"*"})
        if key not in {"ReadBroker","PublishBroker"}:
            statements.append({"Effect":"Deny","Action":"secretsmanager:*","Resource":"*"})
        policy={"Version":"2012-10-17","Statement":statements}
        add(key+"Boundary","AWS::IAM::ManagedPolicy",{"PolicyDocument":policy},
            "Exact purpose ceiling; no role chaining, IAM mutation, worker launch or unrelated capabilities.")
        add(key+"Role","AWS::IAM::Role",{"RoleName":name,"Path":"/personal-dev-agent/",
            "MaxSessionDuration":3600,"PermissionsBoundary":ref(key+"Boundary"),
            "AssumeRolePolicyDocument":{"Version":"2012-10-17","Statement":[{
                "Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]},
            "Policies":[{"PolicyName":"ExactCapabilities","PolicyDocument":policy}]},
            "Dedicated future stage execution identity. Only owner setup may pass roles; no function is created here.")
    broker_arns=[{"Fn::GetAtt":[name+"Role","Arn"]} for name in ("ReadBroker","PublishBroker")]
    add("SecretAccessBoundary","AWS::SecretsManager::ResourcePolicy",{
        "SecretId":ref("AppSecret"),"BlockPublicPolicy":True,
        "ResourcePolicy":{"Version":"2012-10-17","Statement":[{
            "Effect":"Deny","Principal":"*","Action":"secretsmanager:GetSecretValue","Resource":"*",
            "Condition":{"ArnNotEquals":{"aws:PrincipalArn":broker_arns+[
                "arn:aws:iam::145305170734:role/managed/AccountFullAccessRole"]}}}]}},
        "Explicit secret-read denial for browser API, generated workers and other roles, even if later identity policy expands.")
    outputs={"SecretArn":{"Value":ref("AppSecret")}}
    outputs.update({name+"RoleArn":{"Value":{"Fn::GetAtt":[name+"Role","Arn"]}}
                    for name in ("ReadBroker","PublishBroker","Model","AwsRead")})
    for output in outputs.values():
        output["Condition"]="AgentEnvironment"
    return {"AWSTemplateFormatVersion":"2010-09-09", "Description":
        "T40 scoped connector credentials only; placeholder signing secret, separate stage roles, no functions or live activation.",
        "Metadata":{"AWSToolsMetrics":{"AWSAgentToolkit":"aws-cloudformation@3"}},
        "Conditions":{"AgentEnvironment":{"Fn::And":[{"Fn::Equals":[ref("AWS::AccountId"),ACCOUNT]},
            {"Fn::Equals":[ref("AWS::Region"),REGION]}]}},"Resources":resources,"Outputs":outputs}


def main():
    Path("deployment/connectors.json").write_text(json.dumps(template(),indent=2)+"\n")


if __name__ == "__main__":
    main()
