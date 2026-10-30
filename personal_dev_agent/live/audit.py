"""Bounded structured operational events for owner-controlled logging sinks."""
import json
import logging
import re

from personal_dev_agent.state.redaction import SecretRedactor


def emit_event(event, fields, *, logger=None, redactor=None):
    if not isinstance(event, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", event):
        raise ValueError("invalid_audit_event")
    if not isinstance(fields, dict):
        raise ValueError("invalid_audit_fields")
    cleaner = SecretRedactor() if redactor is None else redactor
    payload = {"event": event, "fields": cleaner.clean(fields)}
    encoded = json.dumps(payload, ensure_ascii=True, allow_nan=False, sort_keys=True)
    if len(encoded.encode()) > 16384:
        raise ValueError("audit_event_too_large")
    (logging.getLogger("personal_dev_agent.audit") if logger is None else logger).warning(encoded)
