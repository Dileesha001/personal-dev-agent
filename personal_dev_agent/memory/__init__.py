"""Persistent JARVIS long-term memory, embeddings, commands, context building, and encrypted backup."""
from personal_dev_agent.memory.backup import (
    backup_memory_encrypted, export_memory, restore_memory_encrypted,
    restore_memory_local, restored_memory_image,
)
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
    "backup_memory_encrypted",
    "build_context_messages",
    "cosine_similarity",
    "estimate_tokens",
    "export_memory",
    "handle_memory_command",
    "restore_memory_encrypted",
    "restore_memory_local",
    "restored_memory_image",
    "summarise_conversation",
]
