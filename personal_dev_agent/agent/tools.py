"""Catalogue and argument validation. The initial connectors are simulations."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Tool:
    name: str
    purpose: str
    arguments: tuple[str, ...]
    risk: str
    approval: str
    timeout: float = 3
    result_format: str = "object with ok:boolean and evidence:string"

    def definition(self, repositories):
        properties = {key: {"type": "string", "minLength": 1, "maxLength": 500}
                      for key in self.arguments}
        properties["repository"] = {"type": "string", "enum": sorted(repositories)}
        return {"type": "function", "name": self.name, "description": self.purpose,
                "strict": True, "parameters": {"type": "object", "properties": properties,
                    "required": list(self.arguments), "additionalProperties": False}}

    def validate(self, arguments, repositories):
        if not isinstance(arguments, dict) or set(arguments) != set(self.arguments):
            raise ValueError("Missing or unexpected arguments")
        if any(not isinstance(v, str) or not v.strip() or len(v) > 500 for v in arguments.values()):
            raise ValueError("Arguments must be non-empty bounded strings")
        if arguments["repository"] not in repositories:
            raise ValueError("Repository is outside the owner-approved scope")
        if "branch" in arguments and not re.fullmatch(r"agent/[a-zA-Z0-9_-]{1,80}", arguments["branch"]):
            raise ValueError("Branch must match agent/[a-zA-Z0-9_-]{1,80}")


CATALOGUE = {
    "inspect_repository": Tool("inspect_repository", "Inspect one explicitly selected repository (simulated).",
                               ("repository",), "read", "allowlisted read"),
    "create_draft_pr": Tool("create_draft_pr", "Propose a draft pull request (simulated; owner approval required).",
                           ("repository", "branch", "title"), "write", "approve exact arguments"),
}


class FakeConnector:
    """No network or filesystem side effects. Never represents real GitHub work."""
    def execute(self, name, arguments):
        if name == "inspect_repository":
            return {"ok": True, "evidence": f"SIMULATION: inspected {arguments['repository']}; no GitHub request made"}
        if name == "create_draft_pr":
            return {"ok": True, "evidence": f"SIMULATION: draft PR for {arguments['repository']} on {arguments['branch']}; no PR created"}
        raise ValueError("Unknown connector operation")
