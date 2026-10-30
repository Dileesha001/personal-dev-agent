import copy
import importlib.util
from types import SimpleNamespace
import unittest

from personal_dev_agent.state.cloud import CloudStateStore, runtime_table
from personal_dev_agent.state.store import StateConflict, StateError


class ConditionalFailure(Exception):
    pass


class Table:
    def __init__(self):
        self.items = {}
        self.conflict = False
        self.meta = SimpleNamespace(client=SimpleNamespace(exceptions=SimpleNamespace(
            ConditionalCheckFailedException=ConditionalFailure)))

    def get_item(self, *, Key, ConsistentRead):
        assert ConsistentRead is True
        item = self.items.get(tuple(Key.values()))
        return {} if item is None else {"Item": copy.deepcopy(item)}

    def put_item(self, **arguments):
        item = arguments["Item"]
        key = (item["pk"], item["sk"])
        previous = self.items.get(key)
        if self.conflict or (previous is not None and previous["version"] !=
                arguments.get("ExpressionAttributeValues", {}).get(":expected")):
            raise ConditionalFailure()
        self.items[key] = copy.deepcopy(item)


class CloudStateTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("botocore"), "optional AWS SDK is not installed")
    def test_wrong_account_is_rejected_before_accessing_table(self):
        from unittest.mock import Mock
        session = Mock()
        session.client.return_value.get_caller_identity.return_value = {"Account": "excluded"}
        with self.assertRaises(StateError):
            runtime_table(session, "agent-state")
        session.resource.assert_not_called()

    def test_committed_state_survives_new_controller_and_owner_isolation(self):
        table = Table()
        store = CloudStateStore(table, owner_id="owner")
        job, created = store.create_job("hello", scope={}, request_id="request")
        self.assertTrue(created)
        reopened = CloudStateStore(table, owner_id="owner")
        self.assertEqual(reopened.find_request("request")["id"], job["id"])
        other = CloudStateStore(table, owner_id="other")
        self.assertIsNone(other.find_request("request"))

    def test_conflicting_commit_is_never_silently_replayed(self):
        table = Table()
        store = CloudStateStore(table, owner_id="owner")
        table.conflict = True
        with self.assertRaises(StateConflict):
            store.create_job("hello", scope={}, request_id="request")
        self.assertIsNone(store.find_request("request"))

    def test_corrupt_snapshot_fails_without_overwriting_evidence(self):
        table = Table()
        CloudStateStore(table, owner_id="owner")
        table.items[("owner#owner", "state#v1")]["digest"] = "invalid"
        with self.assertRaises(StateError):
            CloudStateStore(table, owner_id="owner")
        self.assertEqual(table.items[("owner#owner", "state#v1")]["digest"], "invalid")
