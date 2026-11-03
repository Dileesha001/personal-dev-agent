from pathlib import Path
import tempfile
import unittest

import boto3
from boto3.dynamodb.conditions import ConditionExpressionBuilder
from botocore.stub import Stubber, ANY
from botocore.exceptions import ClientError

from personal_dev_agent.state.backup import export_state, restore_cloud
from personal_dev_agent.state.store import StateStore, StateError


class CloudRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        store = StateStore(Path(temporary.name) / "source.db", owner_id="owner")
        self.job, _ = store.create_job("Recover me", scope={}, request_id="restore-retry")
        self.archive = export_state(store)
        self.table = boto3.Session(region_name="ap-southeast-2", aws_access_key_id="test",
            aws_secret_access_key="test").resource("dynamodb").Table("recovery-table")

    def test_real_sdk_restore_uses_atomic_absence_condition(self):
        captured = []
        self.table.meta.client.meta.events.register("before-parameter-build.dynamodb.PutItem",
            lambda params, **kwargs: captured.append(dict(params)))
        with Stubber(self.table.meta.client) as stub:
            stub.add_response("put_item", {}, {"TableName": "recovery-table", "Item": ANY,
                "ConditionExpression": ANY})
            restore_cloud(self.archive, self.table, owner_id="owner")
            stub.assert_no_pending_responses()
        expression = ConditionExpressionBuilder().build_expression(captured[0]["ConditionExpression"])
        self.assertEqual(expression.condition_expression, "attribute_not_exists(#n0)")
        self.assertEqual(expression.attribute_name_placeholders, {"#n0": "pk"})
        self.assertEqual(captured[0]["Item"]["pk"], {"S": "owner#owner"})

    def test_existing_record_and_uncertain_transport_never_replay(self):
        for code in ("ConditionalCheckFailedException", "InternalServerError"):
            with self.subTest(code=code), Stubber(self.table.meta.client) as stub:
                stub.add_client_error("put_item", service_error_code=code)
                with self.assertRaises(ClientError) as caught:
                    restore_cloud(self.archive, self.table, owner_id="owner")
                self.assertEqual(caught.exception.response["Error"]["Code"], code)
                stub.assert_no_pending_responses()

    def test_owner_mismatch_prevents_any_sdk_call(self):
        with Stubber(self.table.meta.client):
            with self.assertRaises(StateError):
                restore_cloud(self.archive, self.table, owner_id="other")
