"""Best-effort private-state redaction, not a general secret detector."""
import json
import os
import re


_SENSITIVE = re.compile(r"(?:^|_)(?:key|token|secret|password|credentials?)(?:_|$)", re.I)


class SecretRedactor:
    def __init__(self, environ=None):
        env = os.environ if environ is None else environ
        self._values = sorted({value for name, value in env.items()
                               if _SENSITIVE.search(name) and isinstance(value, str)
                               and len(value) >= 8}, key=len, reverse=True)

    def clean(self, value):
        if isinstance(value, dict):
            return {key: "[REDACTED]" if _SENSITIVE.search(key) else self.clean(item)
                    for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.clean(item) for item in value]
        if not isinstance(value, str):
            return value
        # JSON strings in messages/tool arguments need structural redaction too.
        if value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
                return json.dumps(self.clean(parsed), ensure_ascii=True, allow_nan=False)
            except (ValueError, TypeError, RecursionError):
                pass
        for secret in self._values:
            value = value.replace(secret, "[REDACTED]")
        value = re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
                       "[REDACTED PRIVATE KEY]", value, flags=re.S)
        value = re.sub(r"(?i)\bBearer\s+[^\s\"']+", "Bearer [REDACTED]", value)
        value = re.sub(r"(?i)\b(api[_-]?key|access[_-]?key|token|secret|password)\s*[:=]\s*"
                       r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)", r"\1=[REDACTED]", value)
        value = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b", "[REDACTED]", value)
        value = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_.-]{20,8192}|github_pat_[A-Za-z0-9_]{20,8192})\b", "[REDACTED]", value)
        return value
