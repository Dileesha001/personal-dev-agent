"""Disposable host infrastructure. Template creation launches no instances."""
import json
from pathlib import Path


def template():
    ref = lambda name: {"Ref": name}
    attr = lambda name, field: {"Fn::GetAtt": [name, field]}
    sub = lambda value: {"Fn::Sub": value}
    resources = {}

    def add(name, kind, properties, why, retain=False):
        resources[name] = {"Type": kind, "Condition": "AgentEnvironment", "Properties": properties,
            "Metadata": {"com.aws.cloudformation.Context": {"why": why, "mutable": "review-required",
                "must": ["No inbound access; generated code only in networkless Docker", "No instance launched by this template"]}}}
        if retain:
            resources[name].update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")

    add("Vpc", "AWS::EC2::VPC", {"CidrBlock": "10.90.0.0/24", "EnableDnsSupport": True, "EnableDnsHostnames": True}, "Dedicated nonpeered worker network.")
    add("Gateway", "AWS::EC2::InternetGateway", {}, "Bootstrap package downloads only; no NAT hourly charge.")
    add("Attachment", "AWS::EC2::VPCGatewayAttachment", {"VpcId": ref("Vpc"), "InternetGatewayId": ref("Gateway")}, "Dedicated gateway attachment.")
    add("Subnet", "AWS::EC2::Subnet", {"VpcId": ref("Vpc"), "CidrBlock": "10.90.0.0/26", "MapPublicIpOnLaunch": False}, "Only explicitly launched worker interfaces receive temporary public IPv4.")
    add("Routes", "AWS::EC2::RouteTable", {"VpcId": ref("Vpc")}, "Dedicated worker routing.")
    add("InternetRoute", "AWS::EC2::Route", {"RouteTableId": ref("Routes"), "DestinationCidrBlock": "0.0.0.0/0", "GatewayId": ref("Gateway")}, "Host HTTPS bootstrap traffic; generated containers have no network.")
    resources["InternetRoute"]["DependsOn"] = "Attachment"
    add("RouteAssociation", "AWS::EC2::SubnetRouteTableAssociation", {"SubnetId": ref("Subnet"), "RouteTableId": ref("Routes")}, "Route only this disposable subnet.")
    add("Firewall", "AWS::EC2::SecurityGroup", {"GroupDescription": "No inbound; HTTPS bootstrap only",
        "VpcId": ref("Vpc"), "SecurityGroupIngress": [], "SecurityGroupEgress": [
            {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "CidrIp": "0.0.0.0/0"}]}, "No SSH or management ingress. Docker's networkless policy isolates generated code from host egress.")
    add("Data", "AWS::S3::Bucket", {"BucketEncryption": {"ServerSideEncryptionConfiguration": [
        {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]},
        "PublicAccessBlockConfiguration": dict.fromkeys(["BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets"], True),
        "VersioningConfiguration": {"Status": "Enabled"}, "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}}, "Private job inputs and bounded result receipts; no CDN access.", True)
    add("DataTls", "AWS::S3::BucketPolicy", {"Bucket": ref("Data"), "PolicyDocument": {"Version": "2012-10-17", "Statement": [
        {"Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [attr("Data", "Arn"), sub("${Data.Arn}/*")],
         "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}}, "Deny non-TLS artifact access.")
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "s3:GetObjectVersion", "Resource": sub("arn:aws:s3:::${CodeBucket}/${CodeKey}"),
         "Condition": {"StringEquals": {"s3:VersionId": ref("CodeVersion")}}},
        {"Effect": "Allow", "Action": "s3:GetObject", "Resource": sub("${Data.Arn}/jobs/*/input.json")},
        {"Effect": "Allow", "Action": "s3:PutObject", "Resource": sub("${Data.Arn}/jobs/*/receipt.json"),
         "Condition": {"StringEquals": {"s3:x-amz-server-side-encryption": "AES256"}}}
    ]}
    add("Boundary", "AWS::IAM::ManagedPolicy", {"PolicyDocument": policy}, "Host can read its sealed controller package and job inputs, and write receipts; no model, GitHub or setup credentials.")
    add("HostRole", "AWS::IAM::Role", {"AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": {"Service": "ec2.amazonaws.com"}}]},
        "PermissionsBoundary": ref("Boundary"), "Policies": [{"PolicyName": "HostArtifacts", "PolicyDocument": policy}]}, "Only trusted host controller can use the instance profile; it is never mounted into generated containers.")
    add("Profile", "AWS::IAM::InstanceProfile", {"Roles": [ref("HostRole")]}, "Host-only temporary artifact credentials.")
    userdata = '''#!/bin/bash
set -euo pipefail
trap 'poweroff' EXIT
systemd-run --unit=agent-lifetime --on-active=15m /usr/sbin/poweroff
dnf install -y docker python3.14 awscli-2
systemctl start docker
mkdir -p /opt/agent
aws s3api get-object --bucket '${CodeBucket}' --key '${CodeKey}' --version-id '${CodeVersion}' --region ap-southeast-2 /opt/package.zip >/dev/null
echo '${CodeSha256}  /opt/package.zip' | sha256sum --check --status
python3.14 -m zipfile -e /opt/package.zip /opt/agent
printf '%s' '{"data_bucket":"${Data}"}' > /opt/agent/host-config.json
cd /opt/agent
PYTHONPATH=/opt/agent python3.14 deployment/cloud_worker_host.py
'''
    add("LaunchTemplate", "AWS::EC2::LaunchTemplate", {"LaunchTemplateData": {
        "ImageId": ref("ImageId"), "InstanceType": "t3.small", "CreditSpecification": {"CpuCredits": "standard"},
        "IamInstanceProfile": {"Arn": attr("Profile", "Arn")}, "InstanceInitiatedShutdownBehavior": "terminate",
        "MetadataOptions": {"HttpTokens": "required", "HttpPutResponseHopLimit": 1, "InstanceMetadataTags": "enabled"},
        "BlockDeviceMappings": [{"DeviceName": "/dev/xvda", "Ebs": {"VolumeSize": 8, "VolumeType": "gp3", "Encrypted": True, "DeleteOnTermination": True}}],
        "NetworkInterfaces": [{"DeviceIndex": 0, "AssociatePublicIpAddress": True, "DeleteOnTermination": True,
            "SubnetId": ref("Subnet"), "Groups": [ref("Firewall")]}],
        "UserData": {"Fn::Base64": sub(userdata)}, "TagSpecifications": [{"ResourceType": "volume", "Tags": [
            {"Key": "AgentStackId", "Value": ref("AWS::StackId")}]}]}}, "Pinned numeric launch version for one disposable host per job; encrypted root disk deletes on termination and host watchdog stops at fifteen minutes.")
    return {"AWSTemplateFormatVersion": "2010-09-09", "Description": "Disposable isolated cloud worker foundation; no instances are launched.",
        "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
        "Parameters": {"CodeBucket": {"Type": "String", "AllowedPattern": "[a-z0-9.-]{3,63}"},
            "CodeKey": {"Type": "String", "AllowedPattern": "runtime/[a-f0-9]{64}\\.zip"},
            "CodeVersion": {"Type": "String", "AllowedPattern": "[A-Za-z0-9_./+=-]{1,1024}"},
            "CodeSha256": {"Type": "String", "AllowedPattern": "[a-f0-9]{64}"},
            "ImageId": {"Type": "AWS::EC2::Image::Id"}},
        "Conditions": {"AgentEnvironment": {"Fn::And": [{"Fn::Equals": [ref("AWS::AccountId"), "145305170734"]},
            {"Fn::Equals": [ref("AWS::Region"), "ap-southeast-2"]}]}}, "Resources": resources,
        "Outputs": {key: {"Condition": "AgentEnvironment", "Value": value} for key, value in {
            "TemplateId": ref("LaunchTemplate"), "TemplateVersion": attr("LaunchTemplate", "LatestVersionNumber"),
            "DataBucket": ref("Data"), "HostRoleArn": attr("HostRole", "Arn")}.items()}}


if __name__ == "__main__":
    Path(__file__).with_suffix(".json").write_text(json.dumps(template(), indent=2) + "\n", encoding="utf-8")
