"""Exact-stack teardown for empty resources, with a reviewable immutable plan.

Nonempty owner data must be exported and separately resolved before this tool
will remove anything. A stack DELETE_COMPLETE alone is never a cleanup receipt.
"""
import argparse
import hashlib
import json
import time
from pathlib import Path

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from deployment.aws_session import setup_session


RETAINED = {"AWS::S3::Bucket", "AWS::DynamoDB::Table", "AWS::SQS::Queue",
    "AWS::Cognito::UserPool", "AWS::Logs::LogGroup"}


def digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def snapshot(cf, name):
    stack = cf.describe_stacks(StackName=name)["Stacks"][0]
    if (not stack["StackId"].startswith("arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-")
            or stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"}):
        raise RuntimeError("teardown_stack_not_owned_or_stable")
    template = cf.get_template(StackName=stack["StackId"])["TemplateBody"]
    if isinstance(template, str):
        template = json.loads(template)
    resources = []
    for page in cf.get_paginator("list_stack_resources").paginate(StackName=stack["StackId"]):
        for resource in page["StackResourceSummaries"]:
            if resource["ResourceStatus"] == "DELETE_COMPLETE":
                continue
            logical = resource["LogicalResourceId"]
            retained = template["Resources"][logical].get("DeletionPolicy") == "Retain"
            if retained and resource["ResourceType"] not in RETAINED:
                raise RuntimeError("unsupported_retained_resource")
            resources.append({"logical_id": logical, "physical_id": resource["PhysicalResourceId"],
                "type": resource["ResourceType"], "retained": retained})
    return {"stack_id": stack["StackId"], "template_sha256": digest(template),
        "resources": sorted(resources, key=lambda item: item["logical_id"])}


class Teardown:
    def __init__(self, session):
        options = Config(connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 1})
        self.clients = {name: session.client(name, config=options) for name in
            ("cloudformation", "s3", "dynamodb", "sqs", "cognito-idp", "logs", "ec2", "cloudfront", "lambda", "events")}
        reads = Config(connect_timeout=3, read_timeout=10,
            retries={"total_max_attempts": 3, "mode": "standard"})
        self.readers = {name: session.client(name, config=reads) for name in self.clients}

    def empty(self, item):
        kind, physical = item["type"], item["physical_id"]
        if kind == "AWS::S3::Bucket":
            result = self.readers["s3"].list_object_versions(Bucket=physical, MaxKeys=1)
            return not result.get("Versions") and not result.get("DeleteMarkers") and not result.get("IsTruncated")
        if kind == "AWS::DynamoDB::Table":
            result = self.readers["dynamodb"].scan(TableName=physical, Limit=1, ConsistentRead=True)
            return not result["Items"] and not result.get("LastEvaluatedKey")
        if kind == "AWS::SQS::Queue":
            values = self.readers["sqs"].get_queue_attributes(QueueUrl=physical, AttributeNames=[
                "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible", "ApproximateNumberOfMessagesDelayed"])["Attributes"]
            return len(values) == 3 and all(int(value) == 0 for value in values.values())
        if kind == "AWS::Cognito::UserPool":
            return not self.readers["cognito-idp"].list_users(UserPoolId=physical, Limit=1)["Users"]
        if kind == "AWS::Logs::LogGroup":
            result = self.readers["logs"].filter_log_events(logGroupName=physical, limit=1)
            return not result["events"] and not result.get("nextToken")
        raise RuntimeError("unsupported_empty_check")

    def preflight(self, plan):
        if snapshot(self.readers["cloudformation"], plan["stack_id"]) != plan:
            raise RuntimeError("teardown_plan_drift")
        instances = self.readers["ec2"].describe_instances(Filters=[
            {"Name": "tag:AgentStackId", "Values": [plan["stack_id"]]},
            {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped", "shutting-down"]}])
        if instances.get("NextToken") or any(reservation.get("Instances") for reservation in instances["Reservations"]):
            raise RuntimeError("active_workers_prevent_teardown")
        for item in plan["resources"]:
            if item["retained"] and not self.empty(item):
                raise RuntimeError("nonempty_retained_resource_requires_export_decision")

    def stop(self, plan):
        for item in plan["resources"]:
            kind, physical = item["type"], item["physical_id"]
            if kind == "AWS::Events::Rule":
                self.clients["events"].disable_rule(Name=physical)
            elif kind == "AWS::Lambda::Function":
                self.clients["lambda"].put_function_concurrency(FunctionName=physical, ReservedConcurrentExecutions=0)
            elif kind == "AWS::CloudFront::Distribution":
                client = self.clients["cloudfront"]
                result = client.get_distribution_config(Id=physical)
                config = result["DistributionConfig"]
                if config["Enabled"]:
                    config["Enabled"] = False
                    client.update_distribution(Id=physical, IfMatch=result["ETag"], DistributionConfig=config)
                deadline = time.monotonic() + 1200
                while time.monotonic() < deadline:
                    current = client.get_distribution(Id=physical)["Distribution"]
                    if current["Status"] == "Deployed" and not current["DistributionConfig"]["Enabled"]:
                        break
                    time.sleep(10)
                else:
                    raise RuntimeError("distribution_disable_unconfirmed")

    def remove_retained(self, item):
        kind, physical = item["type"], item["physical_id"]
        if not self.empty(item):
            raise RuntimeError("retained_resource_changed")
        if kind == "AWS::S3::Bucket":
            self.clients["s3"].delete_bucket(Bucket=physical)
        elif kind == "AWS::DynamoDB::Table":
            self.clients["dynamodb"].delete_table(TableName=physical)
        elif kind == "AWS::SQS::Queue":
            self.clients["sqs"].delete_queue(QueueUrl=physical)
        elif kind == "AWS::Cognito::UserPool":
            self.clients["cognito-idp"].update_user_pool(UserPoolId=physical, DeletionProtection="INACTIVE")
            self.clients["cognito-idp"].delete_user_pool(UserPoolId=physical)
        elif kind == "AWS::Logs::LogGroup":
            self.clients["logs"].delete_log_group(logGroupName=physical)

    def absent(self, item):
        kind, physical = item["type"], item["physical_id"]
        try:
            if kind == "AWS::S3::Bucket":
                self.readers["s3"].head_bucket(Bucket=physical)
            elif kind == "AWS::DynamoDB::Table":
                self.readers["dynamodb"].describe_table(TableName=physical)
            elif kind == "AWS::SQS::Queue":
                self.readers["sqs"].get_queue_attributes(QueueUrl=physical, AttributeNames=["QueueArn"])
            elif kind == "AWS::Cognito::UserPool":
                self.readers["cognito-idp"].describe_user_pool(UserPoolId=physical)
            elif kind == "AWS::Logs::LogGroup":
                groups = self.readers["logs"].describe_log_groups(logGroupNamePrefix=physical, limit=50)["logGroups"]
                return all(group["logGroupName"] != physical for group in groups)
            else:
                raise RuntimeError("unsupported_absence_check")
        except ClientError as error:
            return error.response["Error"]["Code"] in {
                "404", "NoSuchBucket", "ResourceNotFoundException", "AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist"}
        except BotoCoreError:
            # A transport failure is uncertainty, never absence. The bounded
            # observer may retry reads; deletion requests are never replayed.
            return False
        return False

    def apply(self, plan):
        self.preflight(plan)
        print(json.dumps({"phase": "preflight_passed", "stack_id": plan["stack_id"]}), flush=True)
        self.stop(plan)
        # Recheck data after producers have stopped, before the first deletion.
        for item in plan["resources"]:
            if item["retained"] and not self.empty(item):
                raise RuntimeError("retained_resource_changed")
        cf = self.clients["cloudformation"]
        cf.delete_stack(StackName=plan["stack_id"])
        print(json.dumps({"phase": "stack_deletion_requested", "stack_id": plan["stack_id"]}), flush=True)
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            status = cf.describe_stacks(StackName=plan["stack_id"])["Stacks"][0]["StackStatus"]
            if status == "DELETE_COMPLETE":
                break
            if status == "DELETE_FAILED":
                raise RuntimeError("stack_delete_failed")
            time.sleep(10)
        else:
            raise RuntimeError("stack_deletion_unconfirmed")
        for item in plan["resources"]:
            if item["retained"]:
                self.remove_retained(item)
        return self.verify_removed(plan)

    def verify_removed(self, plan):
        status = self.readers["cloudformation"].describe_stacks(StackName=plan["stack_id"])["Stacks"][0]["StackStatus"]
        if status != "DELETE_COMPLETE":
            raise RuntimeError("stack_deletion_unconfirmed")
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if all(self.absent(item) for item in plan["resources"] if item["retained"]):
                break
            time.sleep(5)
        else:
            raise RuntimeError("retained_absence_unconfirmed")
        return {"stack_id": plan["stack_id"], "plan_sha256": digest(plan),
            "stack_deleted": True, "retained_delete_requests": [item for item in plan["resources"] if item["retained"]],
            "absence_verified": True}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stack")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--apply-sha256")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    runner = Teardown(setup_session())
    if args.apply_sha256 or args.verify_only:
        plan = json.loads(args.plan.read_text())
        if (args.apply_sha256 and digest(plan) != args.apply_sha256) or plan["stack_id"] != args.stack:
            raise RuntimeError("teardown_approval_mismatch")
        result = runner.verify_removed(plan) if args.verify_only else runner.apply(plan)
        result["verification_only"] = args.verify_only
        args.plan.with_suffix(".receipt.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result))
    else:
        plan = snapshot(runner.readers["cloudformation"], args.stack)
        runner.preflight(plan)
        args.plan.write_text(json.dumps(plan, indent=2) + "\n")
        print(json.dumps({"stack_id": plan["stack_id"], "plan_sha256": digest(plan)}))


if __name__ == "__main__":
    main()
