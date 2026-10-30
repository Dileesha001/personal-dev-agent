"""Generate the independently deployable owner-login milestone."""
import json
from pathlib import Path


SESSION_CODE = '''import json, os, boto3
from botocore.config import Config
def handler(event, context):
    headers = {"content-type":"application/json", "cache-control":"no-store",
               "x-content-type-options":"nosniff"}
    def reply(status, data):
        return {"statusCode":status, "headers":headers, "body":json.dumps(data)}
    try:
        claims = event["requestContext"]["authorizer"]["jwt"]["claims"]
        if claims.get("sub") != os.environ["OWNER_SUB"] or claims.get("token_use") != "access":
            return reply(403, {"error":"Owner access required"})
        authorization = {k.lower():v for k,v in event.get("headers",{}).items()}.get("authorization", "")
        if not authorization.startswith("Bearer ") or len(authorization)>16400:
            return reply(401, {"error":"Owner login required"})
        client = boto3.client("cognito-idp", region_name="ap-southeast-2", config=Config(
            connect_timeout=3, read_timeout=5, retries={"total_max_attempts":1}))
        try:
            user = client.get_user(AccessToken=authorization[7:])
        except client.exceptions.NotAuthorizedException:
            return reply(401, {"error":"Owner login required"})
        subject = next((a["Value"] for a in user["UserAttributes"] if a["Name"]=="sub"), None)
        if subject != os.environ["OWNER_SUB"]:
            return reply(403, {"error":"Owner access required"})
        return reply(200, {"authenticated":True, "milestone":"hosted-owner-login"})
    except (KeyError, TypeError, ValueError):
        return reply(401, {"error":"Owner login required"})
'''


def template():
    ref = lambda name: {"Ref": name}
    sub = lambda value: {"Fn::Sub": value}
    attr = lambda name, field: {"Fn::GetAtt": [name, field]}
    resources = {}

    def add(name, kind, properties, why, retain=False):
        resources[name] = {"Type": kind, "Condition": "AgentEnvironment", "Properties": properties,
            "Metadata": {"com.aws.cloudformation.Context": {"why": why,
                "must": ["Only agent account 145305170734 in Sydney"], "mutable": "review-required"}}}
        if retain:
            resources[name].update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")

    add("Assets", "AWS::S3::Bucket", {
        "BucketEncryption": {"ServerSideEncryptionConfiguration": [{"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]},
        "PublicAccessBlockConfiguration": dict.fromkeys(["BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets"], True),
        "VersioningConfiguration": {"Status": "Enabled"},
        "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}}, "Private login assets only.", True)
    add("OriginAccess", "AWS::CloudFront::OriginAccessControl", {"OriginAccessControlConfig": {
        "Name": sub("${AWS::StackName}-assets"), "OriginAccessControlOriginType": "s3",
        "SigningBehavior": "always", "SigningProtocol": "sigv4"}}, "Sign private S3 asset reads.")
    add("Api", "AWS::ApiGatewayV2::Api", {"ProtocolType": "HTTP", "Name": sub("${AWS::StackName}-session")}, "Session proof only; no job submission routes.")
    csp = sub("default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://${AWS::StackName}-${AWS::AccountId}.auth.ap-southeast-2.amazoncognito.com; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    add("Headers", "AWS::CloudFront::ResponseHeadersPolicy", {"ResponseHeadersPolicyConfig": {
        "Name": sub("${AWS::StackName}-security"), "SecurityHeadersConfig": {
            "ContentSecurityPolicy": {"ContentSecurityPolicy": csp, "Override": True},
            "ContentTypeOptions": {"Override": True}, "FrameOptions": {"FrameOption": "DENY", "Override": True},
            "ReferrerPolicy": {"ReferrerPolicy": "no-referrer", "Override": True},
            "StrictTransportSecurity": {"AccessControlMaxAgeSec": 31536000, "Override": True}}}}, "Restrict scripts to reviewed local assets and token exchange to the owner pool domain.")
    behavior = {"ViewerProtocolPolicy": "redirect-to-https", "AllowedMethods": ["GET", "HEAD", "OPTIONS"],
        "CachedMethods": ["GET", "HEAD"], "MinTTL": 0, "DefaultTTL": 0, "MaxTTL": 0,
        "ResponseHeadersPolicyId": ref("Headers"), "ForwardedValues": {"QueryString": True, "Cookies": {"Forward": "none"}}}
    api_behavior = {**behavior, "PathPattern": "/api/*", "TargetOriginId": "api",
        "ForwardedValues": {"QueryString": False, "Cookies": {"Forward": "none"}, "Headers": ["Authorization", "Origin"]}}
    add("Distribution", "AWS::CloudFront::Distribution", {"DistributionConfig": {
        "Enabled": True, "DefaultRootObject": "index.html", "PriceClass": "PriceClass_100",
        "ViewerCertificate": {"CloudFrontDefaultCertificate": True},
        "Origins": [{"Id": "assets", "DomainName": attr("Assets", "RegionalDomainName"),
            "OriginAccessControlId": ref("OriginAccess"), "S3OriginConfig": {"OriginAccessIdentity": ""}},
            {"Id": "api", "DomainName": sub("${Api}.execute-api.${AWS::Region}.amazonaws.com"),
             "CustomOriginConfig": {"OriginProtocolPolicy": "https-only", "OriginSSLProtocols": ["TLSv1.2"]}}],
        "DefaultCacheBehavior": {**behavior, "TargetOriginId": "assets"}, "CacheBehaviors": [api_behavior]}}, "Same-origin HTTPS login and uncached session proof.")
    add("AssetPolicy", "AWS::S3::BucketPolicy", {"Bucket": ref("Assets"), "PolicyDocument": {
        "Version": "2012-10-17", "Statement": [
            {"Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [attr("Assets", "Arn"), sub("${Assets.Arn}/*")],
             "Condition": {"Bool": {"aws:SecureTransport": "false"}}},
            {"Effect": "Allow", "Principal": {"Service": "cloudfront.amazonaws.com"}, "Action": "s3:GetObject",
             "Resource": sub("${Assets.Arn}/*"), "Condition": {"StringEquals": {"AWS:SourceArn": sub("arn:aws:cloudfront::${AWS::AccountId}:distribution/${Distribution}")}}}]}}, "Only this distribution can read assets.")
    add("OwnerPool", "AWS::Cognito::UserPool", {"UserPoolTier": "LITE",
        "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True}, "UsernameAttributes": ["email"],
        "MfaConfiguration": "ON", "EnabledMfas": ["SOFTWARE_TOKEN_MFA"],
        "Policies": {"PasswordPolicy": {"MinimumLength": 14, "RequireLowercase": True, "RequireUppercase": True,
            "RequireNumbers": True, "RequireSymbols": True, "TemporaryPasswordValidityDays": 1}},
        "AccountRecoverySetting": {"RecoveryMechanisms": [{"Name": "admin_only", "Priority": 1}]},
        "DeletionProtection": "ACTIVE"}, "Admin-created owner identity with mandatory TOTP; no self registration.", True)
    add("Domain", "AWS::Cognito::UserPoolDomain", {"UserPoolId": ref("OwnerPool"),
        "Domain": sub("${AWS::StackName}-${AWS::AccountId}"), "ManagedLoginVersion": 1}, "Classic hosted UI keeps the Lite feature tier; no paid feature upgrade.")
    add("Client", "AWS::Cognito::UserPoolClient", {"UserPoolId": ref("OwnerPool"), "GenerateSecret": False,
        "AllowedOAuthFlowsUserPoolClient": True, "AllowedOAuthFlows": ["code"],
        "AllowedOAuthScopes": ["openid", "email", "aws.cognito.signin.user.admin"], "SupportedIdentityProviders": ["COGNITO"],
        "CallbackURLs": [sub("https://${Distribution.DomainName}/")], "LogoutURLs": [sub("https://${Distribution.DomainName}/")],
        "EnableTokenRevocation": True, "AccessTokenValidity": 5, "IdTokenValidity": 5, "RefreshTokenValidity": 1,
        "TokenValidityUnits": {"AccessToken": "minutes", "IdToken": "minutes", "RefreshToken": "days"},
        "PreventUserExistenceErrors": "ENABLED"}, "Public PKCE client with short-lived access tokens and revocation.")
    add("Logs", "AWS::Logs::LogGroup", {"LogGroupName": sub("/aws/lambda/${AWS::StackName}-session"), "RetentionInDays": 7}, "Bounded session endpoint runtime logs.", True)
    policy = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": attr("Logs", "Arn")}]}
    add("Boundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": policy}, "Bound session runtime permissions to its own log group.")
    add("Role", "AWS::IAM::Role", {"AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]},
        "PermissionsBoundary": ref("Boundary"), "Policies": [{"PolicyName": "SessionLogs", "PolicyDocument": policy}]}, "No storage, model, GitHub or worker permissions.")
    add("Session", "AWS::Lambda::Function", {"FunctionName": sub("${AWS::StackName}-session"), "Runtime": "python3.13",
        "Handler": "index.handler", "Role": attr("Role", "Arn"), "Timeout": 10, "MemorySize": 128,
        "Environment": {"Variables": {"OWNER_SUB": ref("OwnerSubject")}}, "Code": {"ZipFile": SESSION_CODE}}, "Verify current Cognito token and exact owner subject.")
    add("Authorizer", "AWS::ApiGatewayV2::Authorizer", {"ApiId": ref("Api"), "AuthorizerType": "JWT", "Name": "Owner",
        "IdentitySource": ["$request.header.Authorization"], "JwtConfiguration": {"Audience": [ref("Client")],
        "Issuer": sub("https://cognito-idp.${AWS::Region}.amazonaws.com/${OwnerPool}")}}, "Gateway signature and issuer validation.")
    add("Integration", "AWS::ApiGatewayV2::Integration", {"ApiId": ref("Api"), "IntegrationType": "AWS_PROXY",
        "IntegrationUri": attr("Session", "Arn"), "PayloadFormatVersion": "2.0", "TimeoutInMillis": 12000}, "Bounded synchronous session check.")
    add("Route", "AWS::ApiGatewayV2::Route", {"ApiId": ref("Api"), "RouteKey": "GET /api/session", "AuthorizationType": "JWT",
        "AuthorizerId": ref("Authorizer"), "AuthorizationScopes": ["openid"], "Target": sub("integrations/${Integration}")}, "Only authenticated session proof is exposed.")
    add("Stage", "AWS::ApiGatewayV2::Stage", {"ApiId": ref("Api"), "StageName": "$default", "AutoDeploy": True,
        "DefaultRouteSettings": {"ThrottlingBurstLimit": 5, "ThrottlingRateLimit": 1}}, "Bound pilot request rate.")
    add("Invoke", "AWS::Lambda::Permission", {"FunctionName": ref("Session"), "Action": "lambda:InvokeFunction",
        "Principal": "apigateway.amazonaws.com", "SourceAccount": ref("AWS::AccountId"),
        "SourceArn": sub("arn:aws:execute-api:${AWS::Region}:${AWS::AccountId}:${Api}/*/GET/api/session")}, "Only this API session route can invoke the function.")
    outputs = {"Origin": sub("https://${Distribution.DomainName}"), "Bucket": ref("Assets"),
        "PoolId": ref("OwnerPool"), "ClientId": ref("Client"),
        "AuthDomain": sub("https://${AWS::StackName}-${AWS::AccountId}.auth.ap-southeast-2.amazoncognito.com")}
    return {"AWSTemplateFormatVersion": "2010-09-09", "Description": "Owner login milestone; no job or worker execution.",
        "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
        "Parameters": {"OwnerSubject": {"Type": "String", "Default": "DENY_UNTIL_ENROLLED", "MaxLength": 128}},
        "Conditions": {"AgentEnvironment": {"Fn::And": [{"Fn::Equals": [ref("AWS::AccountId"), "145305170734"]},
            {"Fn::Equals": [ref("AWS::Region"), "ap-southeast-2"]}]}}, "Resources": resources,
        "Outputs": {key: {"Condition": "AgentEnvironment", "Value": value} for key, value in outputs.items()}}


if __name__ == "__main__":
    Path(__file__).with_suffix(".json").write_text(json.dumps(template(), indent=2) + "\n", encoding="utf-8")
