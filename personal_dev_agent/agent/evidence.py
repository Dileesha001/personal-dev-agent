"""Bounded connector receipts. All currently supported receipts are simulations."""
import json
from pathlib import PurePosixPath

from personal_dev_agent.adapters.models.contract import ContractError


def validate_result(raw, call, *, allow_local=False):
    """Validate trusted connector output before exposing it to a model or report.

    Artifact contents remain untrusted data. They never select host files to read
    or grant execution privileges. Live provenance must be implemented separately.
    """
    prefixes = ("SIMULATION:", "LOCAL:") if allow_local else ("SIMULATION:",)
    try:
        if (not isinstance(raw, dict) or not {"ok", "evidence"} <= raw.keys()
                or raw.keys() - {"ok", "evidence", "artifacts"} or type(raw["ok"]) is not bool
                or not isinstance(raw["evidence"], str) or not raw["evidence"].startswith(prefixes)
                or len(raw["evidence"].encode("utf-8")) > 16_384):
            raise ValueError
        artifacts = raw.get("artifacts", [])
        if not isinstance(artifacts, list) or len(artifacts) > 20:
            raise ValueError
        for item in artifacts:
            if not isinstance(item, dict):
                raise ValueError
            kind = item.get("kind")
            if kind == "check":
                if (set(item) != {"kind", "name", "exit_code", "output"}
                        or not isinstance(item["name"], str) or not 1 <= len(item["name"]) <= 200
                        or type(item["exit_code"]) is not int or not 0 <= item["exit_code"] <= 255
                        or not isinstance(item["output"], str) or len(item["output"].encode()) > 16_384):
                    raise ValueError
            elif kind == "changed_file":
                if (set(item) != {"kind", "path", "change", "diff"}
                        or not isinstance(item["path"], str) or not 1 <= len(item["path"]) <= 500
                        or "\\" in item["path"] or ":" in item["path"]
                        or PurePosixPath(item["path"]).is_absolute()
                        or any(part in {"", ".", ".."} for part in item["path"].split("/"))
                        or item["change"] not in {"added", "modified", "deleted"}
                        or not isinstance(item["diff"], str) or len(item["diff"].encode()) > 16_384):
                    raise ValueError
            elif kind == "pull_request":
                if (set(item) != {"kind", "repository", "number", "url"}
                        or call.name != "create_draft_pr" or item["repository"] != call.arguments.get("repository")
                        or type(item["number"]) is not int or not 1 <= item["number"] <= 2**31 - 1
                        or item["url"] != f"https://github.com/{item['repository']}/pull/{item['number']}"):
                    raise ValueError
            else:
                raise ValueError
        if len(json.dumps(raw, allow_nan=False).encode()) > 65_536:
            raise ValueError
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise ContractError("Invalid connector receipt") from None
    # A fresh object prevents a connector from changing a validated receipt.
    return json.loads(json.dumps(raw, allow_nan=False))
