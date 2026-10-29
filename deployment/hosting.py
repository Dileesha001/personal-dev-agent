"""Generate the T28 hosting foundation locally; never call AWS or deploy.

The API integration is deliberately absent until the application supports durable
cloud storage, sessions and dispatch. This template alone is not a hosted agent.
"""
import json
from pathlib import Path

if __package__:
    from .permissions import add_permissions
else:
    from permissions import add_permissions


def ref(name):
    return {"Ref": name}


def sub(value):
    return {"Fn::Sub": value}


def attr(name, attribute):
    return {"Fn::GetAtt": [name, attribute]}


def template():
    resources = {}

    def add(name, kind, properties, why, *, retain=False):
        resources[name] = {
            "Type": kind, "Condition": "AgentEnvironment",
            "Metadata": {"com.aws.cloudformation.Context": {
                "why": why, "must": "Only agent account 145305170734 in ap-southeast-2; no live execution."}},
            "Properties": properties,
        }
        if retain:
            resources[name].update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")

    add("Frontend", "AWS::S3::Bucket", {
        "BucketEncryption": {"ServerSideEncryptionConfiguration": [
            {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]},
        "PublicAccessBlockConfiguration": dict.fromkeys([
            "BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets"], True),
        "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
        "VersioningConfiguration": {"Status": "Enabled"},
    }, "Private static assets; never upload conversations, credentials or worker artifacts.", retain=True)
    add("OriginAccess", "AWS::CloudFront::OriginAccessControl", {
        "OriginAccessControlConfig": {"Name": sub("${AWS::StackName}-frontend"),
            "OriginAccessControlOriginType": "s3", "SigningBehavior": "always", "SigningProtocol": "sigv4"}},
        "Signed private S3 origin access.")
    add("FrontendHeaders", "AWS::CloudFront::ResponseHeadersPolicy", {
        "ResponseHeadersPolicyConfig": {
            "Name": sub("${AWS::StackName}-headers"),
            "SecurityHeadersConfig": {
                "ContentTypeOptions": {"Override": True},
                "FrameOptions": {"FrameOption": "DENY", "Override": True},
                "ReferrerPolicy": {"ReferrerPolicy": "no-referrer", "Override": True},
                "StrictTransportSecurity": {"AccessControlMaxAgeSec": 31536000, "Override": True},
                "ContentSecurityPolicy": {"ContentSecurityPolicy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'", "Override": True},
            }}}, "Deny active content until reviewed hosted frontend and API integration exist.")
    add("Distribution", "AWS::CloudFront::Distribution", {"DistributionConfig": {
        "Enabled": False, "DefaultRootObject": "index.html", "HttpVersion": "http2",
        "PriceClass": "PriceClass_100", "ViewerCertificate": {"CloudFrontDefaultCertificate": True},
        "Origins": [{"Id": "static", "DomainName": attr("Frontend", "RegionalDomainName"),
            "OriginAccessControlId": ref("OriginAccess"), "S3OriginConfig": {"OriginAccessIdentity": ""}}],
        "DefaultCacheBehavior": {"TargetOriginId": "static", "ViewerProtocolPolicy": "https-only",
            "AllowedMethods": ["GET", "HEAD"], "CachedMethods": ["GET", "HEAD"],
            "ForwardedValues": {"QueryString": False, "Cookies": {"Forward": "none"}},
            "ResponseHeadersPolicyId": ref("FrontendHeaders")},
    }}, "Disabled distribution: application integration and funding review must precede exposure.")
    add("FrontendPolicy", "AWS::S3::BucketPolicy", {
        "Bucket": ref("Frontend"), "PolicyDocument": {"Version": "2012-10-17", "Statement": [
            {"Effect": "Deny", "Principal": "*", "Action": "s3:*",
             "Resource": [attr("Frontend", "Arn"), sub("${Frontend.Arn}/*")],
             "Condition": {"Bool": {"aws:SecureTransport": "false"}}},
            {"Effect": "Allow", "Principal": {"Service": "cloudfront.amazonaws.com"},
             "Action": "s3:GetObject", "Resource": sub("${Frontend.Arn}/*"),
             "Condition": {"StringEquals": {"AWS:SourceArn": sub(
                 "arn:${AWS::Partition}:cloudfront::${AWS::AccountId}:distribution/${Distribution}")}}},
        ]}}, "Permit only this distribution and deny insecure transport.")
    add("OwnerPool", "AWS::Cognito::UserPool", {
        "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
        "UserPoolTier": "LITE", "MfaConfiguration": "ON",
        "EnabledMfas": ["SOFTWARE_TOKEN_MFA"],
        "Policies": {"PasswordPolicy": {"MinimumLength": 16, "RequireLowercase": True,
            "RequireUppercase": True, "RequireNumbers": True, "RequireSymbols": True,
            "TemporaryPasswordValidityDays": 1}},
        "AccountRecoverySetting": {"RecoveryMechanisms": [{"Name": "admin_only", "Priority": 1}]},
        "DeletionProtection": "ACTIVE",
    }, "Admin-created users only, TOTP MFA; API must additionally pin the single owner subject.", retain=True)
    add("Conversations", "AWS::DynamoDB::Table", {
        "BillingMode": "PAY_PER_REQUEST", "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"}],
        "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"}],
        "SSESpecification": {"SSEEnabled": True},
        "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True},
    }, "Future transactional owner-scoped state backend; TTL is eventual, not authorization.", retain=True)
    add("FailedJobs", "AWS::SQS::Queue", {"SqsManagedSseEnabled": True,
        "MessageRetentionPeriod": 1209600}, "Failed dispatch references only; never store raw code or secrets.", retain=True)
    add("Jobs", "AWS::SQS::Queue", {"SqsManagedSseEnabled": True,
        "VisibilityTimeout": 900, "MessageRetentionPeriod": 86400,
        "RedrivePolicy": {"deadLetterTargetArn": attr("FailedJobs", "Arn"), "maxReceiveCount": 1}},
        "Future bounded controller dispatch; no consumer or automatic write replay.", retain=True)
    outputs = {
        "FrontendBucket": ref("Frontend"), "DistributionId": ref("Distribution"),
        "CandidateOrigin": sub("https://${Distribution.DomainName}"),
        "OwnerPoolId": ref("OwnerPool"), "ConversationTable": ref("Conversations"),
        "JobQueueUrl": ref("Jobs"), "FailedJobQueueUrl": ref("FailedJobs"),
    }
    outputs.update(add_permissions(add, ref, sub, attr))
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "T28 incomplete hosting foundation. Disabled frontend; no API or worker deployment.",
        "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
        "Conditions": {"AgentEnvironment": {"Fn::And": [
            {"Fn::Equals": [ref("AWS::AccountId"), "145305170734"]},
            {"Fn::Equals": [ref("AWS::Region"), "ap-southeast-2"]}]}},
        "Resources": resources,
        "Outputs": {name: {"Condition": "AgentEnvironment", "Value": value,
            "Description": "Foundation identifier only; hosted acceptance remains pending."}
            for name, value in outputs.items()},
    }


if __name__ == "__main__":
    destination = Path(__file__).with_name("hosting.foundation.json")
    destination.write_text(json.dumps(template(), indent=2) + "\n", encoding="utf-8")
    print(destination)
