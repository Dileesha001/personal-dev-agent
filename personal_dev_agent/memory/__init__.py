"""Persistent JARVIS long-term memory, embeddings, commands, and context building."""
from personal_dev_agent.memory.commands import MemoryCommandResult, handle_memory_command
from personal_dev_agent.memory.context import build_context_messages, estimate_tokens
from personal_dev_agent.memory.embeddings import (
    DEFAULT_EMBED_MODEL, EmbeddingError, OllamaEmbedder, cosine_similarity,
)
from personal_dev_agent.memory.store import MemoryError, MemoryStore
from personal_dev_agent.memory.summarizer import auto_summarise_old_conversations, summarise_conversation

__all__ = [
    "DEFAULT_EMBED_MODEL",
    "EmbeddingError",
    "MemoryCommandResult",
    "MemoryError",
    "MemoryStore",
    "OllamaEmbedder",
    "auto_summarise_old_conversations",
    "build_context_messages",
    "cosine_similarity",
    "estimate_tokens",
    "handle_memory_command",
    "summarise_conversation",
]
