"""Owner recovery CLI. Archives use Windows current-user DPAPI, never stdout."""
import argparse
from pathlib import Path

from personal_dev_agent.github.vault import protect
from personal_dev_agent.memory.backup import backup_memory_encrypted, restore_memory_encrypted
from personal_dev_agent.memory.store import MemoryStore
from personal_dev_agent.state.backup import MAX_ARCHIVE, export_state, restore_local
from personal_dev_agent.state.store import StateStore, StateError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup-local", "backup-hosted", "restore-local", "backup-memory", "restore-memory"))
    parser.add_argument("--owner", required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    if args.archive.suffix.lower() != ".dpapi":
        raise StateError("Use a .dpapi archive filename in private owner storage")
    if args.action == "backup-memory":
        if args.database is None or not args.database.is_file():
            raise StateError("Existing source memory database required")
        mem_store = MemoryStore(args.database, workspace=args.workspace, owner_id=args.owner)
        backup_memory_encrypted(mem_store, args.archive)
        print("Memory backup operation completed; no jobs dispatched.")
        return
    if args.action == "restore-memory":
        if args.database is None:
            raise StateError("Destination memory database required")
        restore_memory_encrypted(args.archive, args.database, owner_id=args.owner)
        print("Memory recovery operation completed; no jobs dispatched.")
        return
    if args.action == "restore-local":
        if args.database is None or args.archive.stat().st_size > MAX_ARCHIVE + 65536:
            raise StateError("Invalid restore arguments")
        archive = protect(args.archive.read_bytes(), decrypt=True)
        restore_local(archive, args.database, owner_id=args.owner)
    else:
        if args.action == "backup-local":
            if args.database is None or not args.database.is_file():
                raise StateError("Existing source database required")
            store = StateStore(args.database, owner_id=args.owner)
        else:
            from botocore.config import Config
            from deployment.aws_session import setup_session
            from personal_dev_agent.state.cloud import CloudStateStore, runtime_table
            session = setup_session()
            stack = session.client("cloudformation", config=Config(connect_timeout=3, read_timeout=5,
                retries={"total_max_attempts": 1})).describe_stacks(StackName="personal-dev-agent-login")["Stacks"][0]
            if not stack["StackId"].startswith(
                    "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-login/"):
                raise StateError("Unexpected source stack")
            parameters = {p["ParameterKey"]: p["ParameterValue"] for p in stack["Parameters"]}
            if parameters.get("OwnerSubject") != args.owner:
                raise StateError("Hosted recovery owner mismatch")
            resources = session.client("cloudformation", config=Config(connect_timeout=3, read_timeout=5,
                retries={"total_max_attempts": 1})).describe_stack_resource(
                    StackName=stack["StackId"], LogicalResourceId="State")["StackResourceDetail"]
            table = runtime_table(session, resources["PhysicalResourceId"])
            if not table.get_item(Key={"pk": "owner#" + args.owner, "sk": "state#v1"},
                                  ConsistentRead=True).get("Item"):
                raise StateError("Hosted owner state absent")
            store = CloudStateStore(table, owner_id=args.owner)
        archive = export_state(store)
        encrypted = protect(archive)
        with args.archive.open("xb") as stream:
            stream.write(encrypted)
    print("Conversation recovery operation completed; no jobs dispatched.")


if __name__ == "__main__":
    main()
