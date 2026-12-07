"""Explicit user memory commands: remember, forget, and profile inspection."""
from dataclasses import dataclass
import re

from personal_dev_agent.memory.store import MemoryStore

_REMEMBER_RE = re.compile(r"^remember(?:\s+that\b|\s*:)?\s+(.+)$", re.IGNORECASE)
_FORGET_RE = re.compile(r"^forget(?:\s+that\b|\s+about\b|\s*:)?\s+(.+)$", re.IGNORECASE)
_PROFILE_RE = re.compile(
    r"^(?:what\s+do\s+you\s+(?:know|remember)\s+about\s+me|show\s+my\s+memories|list\s+(?:my\s+)?memories)[.!?]*$",
    re.IGNORECASE,
)
_PREF_PATTERNS = (
    re.compile(r"^my\s+(?:favorite|favourite|preferred)\s+([A-Za-z0-9 _-]{1,60}?)\s+is\s+(.+)$", re.IGNORECASE),
    re.compile(r"^prefer\s+([A-Za-z0-9 _-]{1,60}?)\s*(?:=|:|\bto\s+be\b)\s*(.+)$", re.IGNORECASE),
    re.compile(r"^i\s+prefer\s+(.+)$", re.IGNORECASE),
)


@dataclass(frozen=True)
class MemoryCommandResult:
    handled: bool
    action: str | None
    reply: str
    data: dict


def _strip_wake_prefix(text: str, assistant_name: str) -> str:
    names = ["jarvis"]
    cleaned_name = (assistant_name or "").strip()
    if cleaned_name and cleaned_name.lower() != "jarvis":
        names.append(cleaned_name)
    escaped = "|".join(re.escape(name) for name in names)
    pattern = re.compile(rf"^(?:hey\s+|ok\s+|okay\s+)?(?:{escaped})[,:\s]+(.+)$", re.IGNORECASE)
    match = pattern.fullmatch(text.strip())
    return match.group(1).strip() if match else text.strip()


def _address(user_title: str) -> str:
    title = (user_title or "").strip()
    return f", {title}" if title else ""


def handle_memory_command(
    message: str,
    memory_store: MemoryStore,
    *,
    user_title: str = "Sir",
    assistant_name: str = "JARVIS",
) -> MemoryCommandResult:
    if not isinstance(message, str) or not message.strip():
        return MemoryCommandResult(False, None, "", {})
    normalized = _strip_wake_prefix(message, assistant_name)
    addr = _address(user_title)

    remember_match = _REMEMBER_RE.fullmatch(normalized)
    if remember_match:
        payload = remember_match.group(1).strip().rstrip(".")
        if not payload:
            return MemoryCommandResult(False, None, "", {})
        for index, pattern in enumerate(_PREF_PATTERNS):
            pref_match = pattern.fullmatch(payload)
            if pref_match:
                if index == 2:
                    key, value = "preference", pref_match.group(1).strip()
                else:
                    key, value = pref_match.group(1).strip(), pref_match.group(2).strip()
                stored = memory_store.set_preference(key, value)
                return MemoryCommandResult(
                    handled=True,
                    action="remember_preference",
                    reply=f"Noted{addr}. I'll remember your preference `{stored['key']}` = {stored['value']}.",
                    data=stored,
                )
        stored = memory_store.add_fact(payload, source="command")
        return MemoryCommandResult(
            handled=True,
            action="remember_fact",
            reply=f"Noted{addr}. I've committed that to memory (#{stored['id']}): {stored['content']}",
            data=stored,
        )

    forget_match = _FORGET_RE.fullmatch(normalized)
    if forget_match:
        target = forget_match.group(1).strip().rstrip(".")
        if not target:
            return MemoryCommandResult(False, None, "", {})
        outcome = memory_store.forget(target)
        count = outcome["deleted"]
        if count == 0:
            reply = f"I found no saved memories matching {target!r}{addr}."
        elif count == 1:
            reply = f"Done{addr}. I've removed 1 matching memory."
        else:
            reply = f"Done{addr}. I've removed {count} matching memories."
        return MemoryCommandResult(handled=True, action="forget", reply=reply, data=outcome)

    if _PROFILE_RE.fullmatch(normalized):
        profile = memory_store.profile()
        prefs = profile["preferences"]
        facts = profile["facts"]
        episodes = profile["episodes"]
        if not (prefs or facts or episodes):
            return MemoryCommandResult(
                handled=True,
                action="profile",
                reply=f"I don't have any saved memories on file yet{addr}.",
                data=profile,
            )
        sections = [f"Here is what I currently have on file{addr}:"]
        if prefs:
            sections.append("Preferences:")
            for pref in prefs:
                sections.append(f"- [preference:{pref['id']}] {pref['key']}: {pref['value']}")
        if facts:
            sections.append("Facts:")
            for fact in facts:
                prefix = f"{fact['key']}: " if fact.get("key") else ""
                sections.append(f"- [fact:{fact['id']}] {prefix}{fact['content']}")
        if episodes:
            sections.append("Conversation Summaries:")
            for ep in episodes:
                sections.append(f"- [episode:{ep['id']}] {ep['title']}: {ep['summary']}")
        return MemoryCommandResult(
            handled=True,
            action="profile",
            reply="\n".join(sections),
            data=profile,
        )

    return MemoryCommandResult(False, None, "", {})
