"""Lambda runtime factories; importing this module makes no AWS calls."""
import os
import copy
import time
from pathlib import Path
from urllib.parse import urlsplit

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.state.cloud import CloudStateStore, runtime_table
from personal_dev_agent.web.cloud_jobs import CloudBrowserJobs, consume_job
from personal_dev_agent.web.lambda_api import handle
from personal_dev_agent.live.cloud_admission import admitted
from personal_dev_agent.live.audit import emit_event


def components(env):
    import boto3
    from botocore.config import Config
    owner = env["AGENT_OWNER_SUBJECT"]
    queue_url = env["AGENT_QUEUE_URL"]
    if not queue_url.startswith("https://sqs.ap-southeast-2.amazonaws.com/145305170734/"):
        raise ValueError("invalid_runtime_queue")
    session = boto3.Session(region_name="ap-southeast-2")
    table = runtime_table(session, env["AGENT_STATE_TABLE"])
    service = AgentService(Settings(workspace=Path("/tmp")),
                           CloudStateStore(table, owner_id=owner))
    service.admission = lambda: admitted(table)
    if Path(__file__).parent.parent.joinpath('live', 'hosted-config.json').is_file():
        from personal_dev_agent.live.hosted_runtime import api_jobs
        service.live_jobs = api_jobs(owner)
    queue = session.client("sqs", region_name="ap-southeast-2", config=Config(
        connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}))
    return service, CloudBrowserJobs(service, queue, queue_url)


def _api_handler(event, context):
    # Reject absent gateway authorizer before creating clients or state.
    from .lambda_api import owner_claims
    config = dict(subject=os.environ["AGENT_OWNER_SUBJECT"],
        issuer=os.environ["AGENT_OWNER_ISSUER"], client_id=os.environ["AGENT_OWNER_CLIENT_ID"],
        gateway_id=os.environ["AGENT_GATEWAY_ID"])
    if owner_claims(event, **config) is None:
        from .api import error
        response = error(401, "authentication_required", "Owner login required")
        return {"statusCode": 401, "headers": dict(response.wire_headers(secure=True)),
                "body": response.body.decode(), "isBase64Encoded": False}
    # API Gateway validates JWT signatures but does not check Cognito revocation.
    # GetUser checks the current token before allowing private state access.
    import boto3
    from botocore.config import Config
    identity = boto3.client("cognito-idp", region_name="ap-southeast-2", config=Config(
        connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}))
    headers = {name.lower(): value for name, value in event.get("headers", {}).items()}
    authorization = headers.get("authorization", "")
    if not authorization.startswith("Bearer ") or len(authorization) > 16400:
        raise ValueError("invalid_owner_token")
    try:
        user = identity.get_user(AccessToken=authorization[7:])
    except identity.exceptions.NotAuthorizedException:
        from .api import error
        response = error(401, "authentication_required", "Owner login required")
        return {"statusCode": 401, "headers": dict(response.wire_headers(secure=True)),
                "body": response.body.decode(), "isBase64Encoded": False}
    if not any(attribute.get("Name") == "sub" and attribute.get("Value") == config["subject"]
               for attribute in user.get("UserAttributes", [])):
        raise ValueError("owner_identity_mismatch")
    service, jobs = components(os.environ)
    forwarded = copy.deepcopy(event)
    expected_gateway_host = config["gateway_id"] + ".execute-api.ap-southeast-2.amazonaws.com"
    if event["requestContext"].get("domainName") != expected_gateway_host:
        raise ValueError("invalid_gateway_domain")
    # CloudFront's API origin uses the execute-api host. The trusted gateway
    # binding above establishes ingress; browser Origin is still checked by Router.
    forwarded["headers"] = {name: value for name, value in forwarded.get("headers", {}).items()
                            if name.lower() != "host"}
    forwarded["headers"]["host"] = urlsplit(os.environ["AGENT_PUBLIC_ORIGIN"]).netloc
    return handle(forwarded, service=service, jobs=jobs,
                  origin=os.environ["AGENT_PUBLIC_ORIGIN"], **config)


def _queue_handler(event, context):
    records = event.get("Records", [])
    expected = os.environ["AGENT_QUEUE_ARN"]
    if not expected.startswith("arn:aws:sqs:ap-southeast-2:145305170734:"):
        raise ValueError("invalid_runtime_queue")
    if len(records) != 1 or any(record.get("eventSource") != "aws:sqs"
            or record.get("eventSourceARN") != expected for record in records):
        raise ValueError("invalid_queue_delivery")
    service, _ = components(os.environ)
    job = consume_job(service, records[0]["body"])
    emit_event("hosted_job_result", {"job_id": job["id"], "status": job["status"],
        "model_mode": "offline_mock", "live_model_calls": 0})
    return {"batchItemFailures": []}


def api_handler(event, context):
    started = time.monotonic()
    try:
        response = _api_handler(event, context)
    except ValueError as failure:
        from .api import error
        status = 503 if str(failure) == "hosted_admission_disabled" else 400
        result = error(status, "request_unavailable", "Request unavailable; check saved state before retrying")
        response = {"statusCode": status, "headers": dict(result.wire_headers(secure=True)),
                    "body": result.body.decode(), "isBase64Encoded": False}
    except Exception as failure:
        from .api import error
        result = error(503, "runtime_unavailable", "Service unavailable; check saved state before retrying")
        emit_event("hosted_api_failure", {"failure_type": type(failure).__name__})
        response = {"statusCode": 503, "headers": dict(result.wire_headers(secure=True)),
                    "body": result.body.decode(), "isBase64Encoded": False}
    emit_event("hosted_api_request", {"status": response["statusCode"],
        "wall_seconds": round(time.monotonic() - started, 6), "live_model_calls": 0})
    return response


def queue_handler(event, context):
    started = time.monotonic()
    try:
        return _queue_handler(event, context)
    except Exception as failure:
        emit_event("hosted_job_failure", {"failure_type": type(failure).__name__})
        raise RuntimeError("hosted_job_unavailable") from None
    finally:
        emit_event("hosted_job_resource_usage", {"wall_seconds": round(time.monotonic() - started, 6),
            "model_mode": "offline_mock", "live_model_calls": 0})
