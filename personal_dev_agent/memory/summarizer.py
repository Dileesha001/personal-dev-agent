"""Conversation summarizer for episodic long-term memory."""
from datetime import datetime, timedelta, timezone

from personal_dev_agent.adapters.models.contract import Message, ModelRequest, ProviderError, call_model
from personal_dev_agent.memory.store import MemoryStore
from personal_dev_agent.state.redaction import SecretRedactor


def _extract_dialogue(conversation: dict, redactor: SecretRedactor) -> list[tuple[str, str]]:
    turns: list[tuple[str, str]] = []
    for job in conversation.get("jobs", []):
        snapshot = job.get("snapshot") or {}
        for message in snapshot.get("messages", []):
            role = message.get("role")
            content = message.get("content", "")
            if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
                turns.append((role, redactor.clean(content.strip())))
    return turns


def _deterministic_summary(title: str, turns: list[tuple[str, str]], *, max_chars: int) -> str:
    if not turns:
        return title[:max_chars]
    user_lines = [text for role, text in turns if role == "user"]
    assistant_lines = [text for role, text in turns if role == "assistant"]
    parts = [f"Topic: {title}."]
    if user_lines:
        parts.append(f"User asked: {user_lines[0][:180]}")
        if len(user_lines) > 1:
            parts.append(f"Follow-up: {user_lines[-1][:140]}")
    if assistant_lines:
        parts.append(f"Outcome: {assistant_lines[-1][:200]}")
    combined = " ".join(parts).strip()
    if len(combined) > max_chars:
        return combined[: max(0, max_chars - 3)].rstrip() + "..."
    return combined


def summarise_conversation(
    conversation: dict,
    *,
    provider=None,
    max_chars: int = 600,
    redactor: SecretRedactor | None = None,
) -> tuple[str, int]:
    """Produce a concise redacted summary and message count for one conversation."""
    cleaner = SecretRedactor() if redactor is None else redactor
    title = cleaner.clean(str(conversation.get("title") or "Conversation").strip())[:200]
    turns = _extract_dialogue(conversation, cleaner)
    if not turns:
        return title[:max_chars], 0
    if provider is not None:
        transcript = "\n".join(f"{role.upper()}: {text[:300]}" for role, text in turns[-12:])
        prompt = (
            "Summarize this conversation in 2-3 concise factual sentences. "
            "Do not invent actions or include credentials.\n\n" + transcript[:3200]
        )
        request = ModelRequest(
            (
                Message("system", "Summarize the conversation transcript concisely and factually."),
                Message("user", prompt),
            ),
            max_output_tokens=200,
            timeout_seconds=15,
        )
        try:
            response = call_model(provider, request)
            if response.mode == "local" and response.status == "completed" and response.answer is not None:
                cleaned = cleaner.clean(response.answer.text.strip())
                if cleaned:
                    if len(cleaned) > max_chars:
                        cleaned = cleaned[: max(0, max_chars - 3)].rstrip() + "..."
                    return cleaned, len(turns)
        except ProviderError:
            pass
    return _deterministic_summary(title, turns, max_chars=max_chars), len(turns)


def auto_summarise_old_conversations(
    state_store,
    memory_store: MemoryStore,
    *,
    older_than_hours: float = 24.0,
    now: datetime | None = None,
    provider=None,
) -> list[dict]:
    """Summarise inactive conversations older than cutoff that lack an up-to-date episode."""
    current = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    cutoff = current - timedelta(hours=older_than_hours)
    existing = {ep["conversation_id"]: ep for ep in memory_store.list_episodes(limit=500)}
    saved: list[dict] = []
    for item in state_store.history():
        conv_id = item["id"]
        try:
            updated_at = datetime.fromisoformat(item["updated_at"]).astimezone(timezone.utc)
        except (KeyError, ValueError, TypeError):
            continue
        if updated_at > cutoff:
            continue
        prior = existing.get(conv_id)
        if prior is not None:
            try:
                ep_updated = datetime.fromisoformat(prior["updated_at"]).astimezone(timezone.utc)
                if ep_updated >= updated_at:
                    continue
            except ValueError:
                pass
        full_conv = state_store.history(conversation_id=conv_id)
        jobs = full_conv.get("jobs", [])
        if any(job.get("status") in {"queued", "running"} for job in jobs):
            continue
        summary, count = summarise_conversation(full_conv, provider=provider, redactor=memory_store.redactor)
        if count == 0:
            continue
        title = full_conv.get("title") or "Conversation"
        episode = memory_store.upsert_episode(conv_id, title, summary, count)
        saved.append(episode)
    return saved
