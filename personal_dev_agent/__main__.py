import argparse
from dataclasses import replace
import json

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.adapters.models.contract import Message, ModelRequest, ProviderError
from personal_dev_agent.config import ConfigurationError, load_settings
from personal_dev_agent.state import StateError


def main():
    parser = argparse.ArgumentParser(description="Offline agent smoke test")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--message")
    action.add_argument("--web", action="store_true", help="Start the local browser interface")
    action.add_argument("--tray", action="store_true", help="Start the JARVIS system-tray launcher and hotkey")
    action.add_argument("--desktop", action="store_true", help="Launch the native JARVIS desktop shell window")
    action.add_argument("--briefing", action="store_true", help="Print the local JARVIS morning briefing")
    action.add_argument("--history", action="store_true", help="List saved conversations or show one")
    action.add_argument("--delete-conversation", metavar="ID", help="Delete an inactive conversation")
    action.add_argument("--review-approval", metavar="ID", help="Display the exact stored simulated action")
    action.add_argument("--approve", metavar="ID", help="Approve the reviewed simulation")
    action.add_argument("--reject", metavar="ID", help="Reject the reviewed simulation")
    action.add_argument("--revoke", metavar="ID", help="Revoke an unused approval")
    action.add_argument("--resume-approved", metavar="ID", help="Dispatch one approved simulation once")
    action.add_argument("--demo-proposal", action="store_true", help="Save an offline draft-PR proposal")
    action.add_argument("--report", metavar="JOB_ID", help="Show an evidence-derived saved job report")
    action.add_argument("--read-workspace", metavar="RELATIVE_PATH", help="Read one bounded workspace text file")
    parser.add_argument("--plan-digest", help="Exact SHA-256 digest shown by review")
    parser.add_argument("--plan-version", type=int, help="Exact plan version shown by review")
    parser.add_argument("--conversation", metavar="ID", help="Conversation for a message or history lookup")
    parser.add_argument("--request-id", help="Stable identifier for retrying the same request safely")
    parser.add_argument("--model", choices=("mock", "ollama"), help="Select local model provider (mock or ollama)")
    parser.add_argument("--stream", action="store_true", help="Stream local model response tokens to stdout")
    parser.add_argument("--hotkey", default="ctrl+shift+space", help="Global push-to-talk hotkey for --tray")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    approval_action = args.review_approval or args.approve or args.reject or args.revoke or args.resume_approved
    deciding = args.approve or args.reject or args.revoke
    if args.stream and (args.web or args.tray or args.desktop or args.briefing or args.history or args.delete_conversation
                        or args.demo_proposal or args.report or args.read_workspace is not None or approval_action
                        or args.conversation or args.request_id):
        parser.error("--stream is only supported for direct chat messages")
    if (approval_action or args.report) and (args.conversation or args.request_id):
        parser.error("Approval and report actions use only their stored identifier")
    if args.read_workspace is not None and (args.conversation or args.request_id):
        parser.error("Workspace reads do not accept conversation or request identifiers")
    if deciding and (args.plan_digest is None or args.plan_version is None):
        parser.error("Decisions require --plan-digest and --plan-version from review")
    if not deciding and (args.plan_digest is not None or args.plan_version is not None):
        parser.error("Plan bindings are only accepted for approval decisions")
    if args.request_id and (args.history or args.delete_conversation):
        parser.error("History actions do not accept a request identifier")
    if args.delete_conversation and args.conversation:
        parser.error("Deletion takes its own conversation identifier")
    try:
        settings = load_settings()
    except ConfigurationError as error:
        parser.exit(2, f"Configuration error: {error}\n")
    if args.model == "ollama":
        settings = replace(settings, model_provider="ollama", model_name=settings.jarvis_ollama_model)
    elif args.model == "mock":
        settings = replace(settings, model_provider="mock", model_name="offline-mock")
    if args.web:
        if args.conversation or args.request_id:
            parser.error("Web startup does not accept a conversation or request identifier")
        from personal_dev_agent.web.server import serve
        try:
            serve(args.port, settings=settings)
        except StateError as error:
            parser.exit(1, f"State error: {error}\n")
        except ValueError:
            parser.exit(2, "Web configuration error: set AGENT_OWNER_SECRET to a random secret of at least 32 characters\n")
        return
    if args.tray:
        if args.conversation or args.request_id:
            parser.error("Tray startup does not accept a conversation or request identifier")
        from personal_dev_agent.web.tray import TrayConfig, run_tray
        try:
            tray_cfg = TrayConfig(
                web_url=f"http://127.0.0.1:{args.port}",
                voice_url=settings.jarvis_voice_url,
                hotkey=args.hotkey,
            )
        except ConfigurationError as error:
            parser.exit(2, f"Tray configuration error: {error}\n")
        run_tray(tray_cfg)
        return
    if args.desktop:
        if args.conversation or args.request_id:
            parser.error("Desktop startup does not accept a conversation or request identifier")
        from personal_dev_agent.desktop.launcher import launch_desktop
        try:
            code = launch_desktop(port=args.port, hotkey=args.hotkey, settings=settings)
        except ConfigurationError as error:
            parser.exit(2, f"Desktop configuration error: {error}\n")
        if code:
            parser.exit(code)
        return
    if args.briefing:
        if args.conversation or args.request_id:
            parser.error("Briefing does not accept a conversation or request identifier")
        from personal_dev_agent.proactive import build_morning_briefing, create_proactive_runtime
        runtime = create_proactive_runtime(settings)
        briefing = build_morning_briefing(
            workspace=settings.workspace,
            notes_store=runtime.notes_store,
            proactive_store=runtime.store,
            location=settings.jarvis_briefing_location,
            assistant_name=settings.jarvis_assistant_name,
            user_title=settings.jarvis_user_title,
        )
        print(briefing["summary_text"])
        return
    try:
        if args.read_workspace is not None:
            from dataclasses import asdict
            from personal_dev_agent.policy.workspace import WorkspaceReader, WorkspaceReadError
            try:
                print(json.dumps(asdict(WorkspaceReader.from_settings(settings).read_text(args.read_workspace))))
            except WorkspaceReadError as error:
                parser.exit(1, f"Workspace read error: {error}\n")
            return
        if args.message is not None and (not args.message.strip() or len(args.message) > 4000):
            raise ProviderError("invalid_request")
        if args.stream:
            from personal_dev_agent.adapters.models.mock import MockModel
            from personal_dev_agent.adapters.models.ollama import OllamaModel
            from personal_dev_agent.agent.instructions import INSTRUCTIONS
            prompt = args.message if args.message is not None else "Hello"
            request = ModelRequest(
                (Message("system", INSTRUCTIONS), Message("user", prompt)),
                max_output_tokens=settings.max_output_tokens,
                timeout_seconds=settings.tool_timeout_seconds,
            )
            if settings.model_provider == "ollama":
                for chunk in OllamaModel.from_settings(settings, fallback_to_mock=True).stream(request):
                    if chunk.delta:
                        print(chunk.delta, end="", flush=True)
                print()
            else:
                print(MockModel().respond(request).answer.text)
            return
        service = AgentService(settings)
        if args.report:
            from personal_dev_agent.agent.reports import render_report
            print(render_report(service.store.get_job(args.report)["report"]))
        elif args.review_approval:
            print(json.dumps(service.store.review_approval(args.review_approval), indent=2))
        elif deciding:
            decision = "approved" if args.approve else "rejected" if args.reject else "revoked"
            print(json.dumps(service.decide_approval(deciding, decision=decision,
                             digest=args.plan_digest, version=args.plan_version), indent=2))
        elif args.resume_approved:
            print(json.dumps(service.resume_approved(args.resume_approved), indent=2))
        elif args.demo_proposal:
            from personal_dev_agent.adapters.models.responses import FakeResponsesModel
            if len(settings.repositories) != 1:
                raise StateError("The offline demo requires exactly one configured repository")
            record = service.submit("Create a draft PR for " + next(iter(settings.repositories)), provider=FakeResponsesModel(),
                                    operations=("create_draft_pr",), conversation_id=args.conversation,
                                    request_id=args.request_id)
            print(json.dumps(record, indent=2))
        elif args.history:
            print(json.dumps(service.store.history(conversation_id=args.conversation), indent=2))
        elif args.delete_conversation:
            service.store.delete_conversation(args.delete_conversation)
            print("Conversation deleted")
        else:
            record = service.submit(args.message if args.message is not None else "Hello",
                                    conversation_id=args.conversation, request_id=args.request_id)
            if record["status"] == "completed":
                print(record["snapshot"]["answer"]["text"])
            else:
                print(f"Saved job {record['id']}: {record['status']}")
                from personal_dev_agent.agent.reports import render_report
                print(render_report(record["report"]))
    except ProviderError as error:
        parser.exit(1, f"Model error: {error}\n")
    except StateError as error:
        parser.exit(1, f"State error: {error}\n")


if __name__ == "__main__":
    main()
