import copy
import unittest
from unittest.mock import Mock

from personal_dev_agent.web.lambda_api import handle, owner_claims


def event():
    return {"version": "2.0", "rawPath": "/api/history", "rawQueryString": "",
        "headers": {"host": "agent.example"}, "requestContext": {
            "apiId": "gateway", "http": {"method": "GET"},
            "authorizer": {"jwt": {"claims": {"sub": "owner", "iss": "issuer",
                "client_id": "client", "token_use": "access", "exp": "9999999999"}}}}}


class LambdaApiTests(unittest.TestCase):
    def test_owner_binding_rejects_every_claim_drift(self):
        settings = dict(subject="owner", issuer="issuer", client_id="client", gateway_id="gateway")
        self.assertEqual(owner_claims(event(), **settings), "owner")
        for key, value in (("sub", "other"), ("iss", "other"), ("client_id", "other"),
                           ("token_use", "id"), ("exp", "0"), ("exp", "nan")):
            changed = event()
            changed["requestContext"]["authorizer"]["jwt"]["claims"][key] = value
            self.assertIsNone(owner_claims(changed, **settings))
        changed = event()
        changed["requestContext"]["apiId"] = "foreign"
        self.assertIsNone(owner_claims(changed, **settings))

    def test_missing_authorizer_never_reads_private_state(self):
        service = Mock()
        result = handle({}, service=service, jobs=Mock(), origin="https://agent.example",
            subject="owner", issuer="issuer", client_id="client", gateway_id="gateway")
        self.assertEqual(result["statusCode"], 401)
        self.assertEqual(result["headers"]["cache-control"], "no-store")
        self.assertEqual(service.mock_calls, [])

    def test_empty_owner_configuration_fails_closed(self):
        self.assertIsNone(owner_claims(event(), subject="", issuer="issuer",
                                      client_id="client", gateway_id="gateway"))
