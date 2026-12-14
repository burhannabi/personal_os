"""Task-aware local Ollama model router enforcing MacBook-safe defaults."""

from typing import Literal

from app.ai.ollama_client import OllamaClient
from app.core.config import Settings

AgentModelTask = Literal[
    "classification",
    "memory_extraction",
    "planning",
    "reasoning",
    "verification",
    "embedding",
]


class ModelRouter:
    """Maps specialist agent tasks to Ollama models configured in application settings."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.embed_model = settings.ollama_embed_model
        self.chat_model = settings.ollama_chat_model
        self.classification_model = (
            settings.ollama_classification_model or settings.ollama_chat_model
        )
        self.reasoning_model = settings.ollama_reasoning_model or settings.ollama_chat_model
        self.verification_model = settings.ollama_verification_model or settings.ollama_chat_model

    def get_model(self, task: AgentModelTask) -> str:
        """Resolve the configured model name for an agent or pipeline task."""
        if task == "embedding":
            return self.embed_model
        if task == "classification":
            return self.classification_model
        if task in {"memory_extraction", "planning", "reasoning"}:
            return self.reasoning_model
        if task == "verification":
            return self.verification_model
        raise ValueError(f"Unsupported task: {task}")

    def client_for(
        self, task: AgentModelTask, *, base_client: OllamaClient | None = None
    ) -> OllamaClient:
        """Build an OllamaClient targeting the resolved task model, preserving base overrides."""
        target_model = self.get_model(task)
        if base_client is not None:
            return base_client.with_chat_model(target_model)
        return OllamaClient(
            base_url=self.settings.ollama_base_url,
            embed_model=self.embed_model,
            chat_model=target_model,
            enabled=self.settings.ollama_enabled,
            timeout_seconds=self.settings.ollama_timeout_seconds,
        )
