"""HTTP API v2 adapter. Invocation must be restricted to the configured gateway.

JWT verification belongs to the API Gateway Cognito JWT authorizer. Claims in
arbitrary caller JSON are not credentials; direct public invocation is forbidden.
"""
import base64
import binascii
import time
import math

from .api import Router, RequestError, error


def owner_claims(event, *, subject, issuer, client_id, gateway_id, clock=time.time):
    try:
        context = event["requestContext"]
        claims = context["authorizer"]["jwt"]["claims"]
        expires = float(claims["exp"])
        if (not all(isinstance(value, str) and value for value in
                    (subject, issuer, client_id, gateway_id))
                or context["apiId"] != gateway_id or claims["sub"] != subject
                or claims["iss"] != issuer or claims["client_id"] != client_id
                or claims["token_use"] != "access" or not math.isfinite(expires)
                or expires <= clock()):
            return None
        return subject
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


class GatewayOwner:
    def __init__(self, subject):
        self.subject = subject

    def owner(self, cookie):
        return self.subject


def handle(event, *, service, jobs, origin, subject, issuer, client_id, gateway_id):
    owner = owner_claims(event, subject=subject, issuer=issuer,
                         client_id=client_id, gateway_id=gateway_id)
    if owner is None:
        response = error(401, "authentication_required", "Owner login required")
    else:
        router = Router(origin=origin, auth=GatewayOwner(owner), service=service,
                        settings=service.settings, browser_jobs=jobs,
                        live_jobs=getattr(service, 'live_jobs', None))
        try:
            context = event["requestContext"]
            if event.get("version") != "2.0" or event.get("rawQueryString", ""):
                raise ValueError
            path = event["rawPath"]
            if path in {"/api/login", "/api/logout"}:
                response = error(404, "unavailable", "Use hosted identity login or logout")
            else:
                encoded = event.get("body") or ""
                if not isinstance(encoded, str) or len(encoded) > 22000:
                    raise ValueError
                body = (base64.b64decode(encoded, validate=True) if event.get("isBase64Encoded")
                        else encoded.encode("utf-8"))
                headers = list(event.get("headers", {}).items())
                if event.get("cookies"):
                    headers.append(("cookie", "; ".join(event["cookies"])))
                request = router.prepare(context["http"]["method"], path, headers, scheme="https")
                response = router.handle(request, body)
        except RequestError as failure:
            response = failure.response
        except (KeyError, TypeError, ValueError, binascii.Error, UnicodeError):
            response = error(400, "invalid_gateway_request", "Invalid gateway request")
    return {"statusCode": response.status,
            "headers": dict(response.wire_headers(secure=True)),
            "body": response.body.decode("utf-8"), "isBase64Encoded": False}
