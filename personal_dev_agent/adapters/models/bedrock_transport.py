"""Explicit host-side SDK transport. Never used by the generated-code worker."""
import json
from contextlib import closing
import multiprocessing
import os
import time

from personal_dev_agent.adapters.models.bedrock import (
    ACCOUNT_ID, MAX_BYTES, MODEL_ID, REGION, bounded_json,
)
from personal_dev_agent.adapters.models.contract import ProviderError


class _Body:
    def __init__(self, data):
        self.data = data

    def stream(self):
        yield self.data


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError


class _BoundedSession:
    """Cap HTTP bytes before botocore buffers/parses JSON, including error bodies.

    This small integration uses the locked SDK's endpoint HTTP-session seam.
    SDK upgrades must rerun the raw-body tests as well as Stubber tests.
    """
    def __init__(self, session):
        self.session = session

    def send(self, request):
        from botocore.awsrequest import AWSResponse

        request.stream_output = True
        response = self.session.send(request)
        try:
            length = response.headers.get("content-length")
            if (length is not None and (len(str(length)) > 8 or not str(length).isdigit()
                                       or int(length) > MAX_BYTES)
                    or response.headers.get("content-encoding", "identity") != "identity"):
                raise ProviderError("invalid_response")
            chunks, size = [], 0
            for chunk in response.raw.stream(amt=8192, decode_content=False):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ProviderError("invalid_response")
                chunks.append(chunk)
            if length is not None and int(length) != size:
                raise ProviderError("invalid_response")
            data = b"".join(chunks)
            if "json" in response.headers.get("content-type", ""):
                try:
                    json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
                except (ValueError, UnicodeError, RecursionError):
                    raise ProviderError("invalid_response") from None
            return AWSResponse(response.url, response.status_code, response.headers, _Body(data))
        finally:
            response.raw.close()

    def close(self):
        self.session.close()


def _bound_client(client):
    if not isinstance(client._endpoint.http_session, _BoundedSession):
        client._endpoint.http_session = _BoundedSession(client._endpoint.http_session)
    return client


def _sdk_call(payload, timeout):
    # Optional imports occur only after the explicit transport gate, in a child.
    import boto3
    from botocore.config import Config
    from botocore.exceptions import (
        BotoCoreError, ClientError, ConnectTimeoutError, CredentialRetrievalError,
        LoginError, NoCredentialsError, PartialCredentialsError, ProfileNotFound,
        ReadTimeoutError, SSOTokenLoadError, TokenRetrievalError, UnauthorizedSSOTokenError,
    )

    config = Config(region_name=REGION, connect_timeout=min(3, timeout),
                    read_timeout=timeout, retries={"total_max_attempts": 1, "mode": "standard"},
                    ignore_configured_endpoint_urls=True, signature_version="v4")
    try:
        # A separate Bedrock bearer token would not be bound to the STS identity.
        if os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
            raise ProviderError("authentication")
        session = boto3.Session(region_name=REGION)
        credentials = session.get_credentials()
        if credentials is None:
            raise ProviderError("authentication")
        frozen = credentials.get_frozen_credentials()
        auth = {"aws_access_key_id": frozen.access_key,
                "aws_secret_access_key": frozen.secret_key, "aws_session_token": frozen.token}
        with closing(session.client("sts", config=config,
                            endpoint_url=f"https://sts.{REGION}.amazonaws.com", **auth)) as sts:
            _bound_client(sts)
            identity = sts.get_caller_identity()
        arn = identity.get("Arn", "")
        if (identity.get("Account") != ACCOUNT_ID or not isinstance(arn, str)
                or not arn.startswith(f"arn:aws:sts::{ACCOUNT_ID}:assumed-role/")
                or ":assumed-role/AccountFullAccessRole/" in arn):
            raise ProviderError("authentication")
        with closing(session.client("bedrock-runtime", config=config,
                endpoint_url=f"https://bedrock-runtime.{REGION}.amazonaws.com", **auth)) as client:
            _bound_client(client)
            return client.converse(**payload)
    except ProviderError:
        raise
    except (NoCredentialsError, PartialCredentialsError, CredentialRetrievalError,
            ProfileNotFound, LoginError, SSOTokenLoadError, TokenRetrievalError,
            UnauthorizedSSOTokenError):
        raise ProviderError("authentication") from None
    except (ConnectTimeoutError, ReadTimeoutError):
        raise ProviderError("timeout") from None
    except ClientError as error:
        # SDK exception bodies may contain prompts/credentials. Only inspect codes.
        code = error.response.get("Error", {}).get("Code")
        mapping = {
            "AccessDeniedException": "authentication", "ExpiredTokenException": "authentication",
            "ExpiredToken": "authentication", "InvalidClientTokenId": "authentication",
            "UnrecognizedClientException": "authentication", "InvalidSignatureException": "authentication",
            "ThrottlingException": "rate_limit", "ServiceQuotaExceededException": "rate_limit",
            "ModelTimeoutException": "timeout", "ValidationException": "invalid_request",
            "ResourceNotFoundException": "unavailable",
        }
        raise ProviderError(mapping.get(code, "unavailable")) from None
    except BotoCoreError:
        raise ProviderError("unavailable") from None


def _sdk_worker(connection, payload, timeout):
    try:
        try:
            result = _sdk_call(payload, timeout)
            response = {"result": result}
            encoded = bounded_json(response, "invalid_response").encode("utf-8")
        except ProviderError as error:
            encoded = json.dumps({"error": error.code}).encode()
        except Exception:
            encoded = b'{"error":"unavailable"}'
        connection.send_bytes(encoded)
    except Exception:
        pass
    finally:
        connection.close()


def _invoke(payload, timeout, cancel, worker=_sdk_worker):
    deadline = time.monotonic() + timeout
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(target=worker, args=(child, payload, timeout), daemon=True)
    started = False
    try:
        process.start()
        started = True
        child.close()
        while True:
            if cancel is not None and cancel.is_set():
                # Cancellation has no common contract code yet; never claim success.
                raise ProviderError("disabled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderError("timeout")
            if parent.poll(min(remaining, 0.02)):
                wire = parent.recv_bytes(MAX_BYTES)
                if time.monotonic() >= deadline:
                    raise ProviderError("timeout")
                if cancel is not None and cancel.is_set():
                    raise ProviderError("disabled")
                response = json.loads(wire)
                if not isinstance(response, dict):
                    raise ProviderError("invalid_response")
                if set(response) == {"error"}:
                    raise ProviderError(response["error"])
                if set(response) != {"result"}:
                    raise ProviderError("invalid_response")
                return response["result"]
            if not process.is_alive():
                raise ProviderError("unavailable")
    except ProviderError:
        raise
    except (EOFError, OSError, ValueError, TypeError):
        raise ProviderError("unavailable") from None
    finally:
        parent.close()
        child.close()
        if started:
            if process.is_alive():
                process.terminate()
            process.join(timeout=1)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
            process.close()


class BedrockTransport:
    """No default activation. T21 must supply eligibility and usage admission.

    enabled is an explicit trusted-controller seam, never parsed from env/chat.
    SDK/credential/network work is bounded by a disposable host process deadline.
    A timeout cannot undo a request already received/billed by the provider.
    """
    def __init__(self, *, enabled=False, cancel=None, admission=None):
        if type(enabled) is not bool:
            raise ProviderError("invalid_request")
        self.enabled = enabled
        self.cancel = cancel
        self.admission = admission

    def converse(self, payload, timeout_seconds):
        if not self.enabled or (self.cancel is not None and self.cancel.is_set()):
            raise ProviderError("disabled")
        if (not isinstance(payload, dict) or payload.get("modelId") != MODEL_ID
                or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 300):
            raise ProviderError("invalid_request")
        bounded_json(payload, "invalid_request")
        if self.admission is None:
            raise ProviderError("disabled")
        self.admission.dispatch(payload)
        return _invoke(payload, timeout_seconds, self.cancel)
