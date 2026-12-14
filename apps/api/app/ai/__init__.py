"""Local LLM and embedding provider clients (Ollama)."""

from app.ai.ollama_client import (
    OllamaClient,
    OllamaError,
    OllamaHealth,
    OllamaUnavailableError,
    build_rag_chat_messages,
)

__all__ = [
    "OllamaClient",
    "OllamaError",
    "OllamaHealth",
    "OllamaUnavailableError",
    "build_rag_chat_messages",
]
