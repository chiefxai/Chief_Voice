"""Platform-wide catalog of provider identities and runtime factories."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .contracts import RuntimeAdapter


@dataclass(frozen=True, slots=True)
class ProviderDefinition:
    id: str
    label: str
    kind: Literal["telephony", "core_engine"]
    runtime_factory: Callable[..., RuntimeAdapter] | None = None


PROVIDERS: dict[str, ProviderDefinition] = {}


def register_provider(provider: ProviderDefinition) -> None:
    existing = PROVIDERS.get(provider.id)
    if existing is not None and existing != provider:
        raise ValueError(f"Provider ID already registered: {provider.id}")
    PROVIDERS[provider.id] = provider


def get_provider(provider_id: str) -> ProviderDefinition | None:
    return PROVIDERS.get(provider_id)


def provider_label(provider_id: str | None) -> str:
    definition = get_provider(provider_id) if provider_id else None
    return definition.label if definition else (provider_id or "Provider")


def _huggingface_runtime(socket, on_event=None) -> RuntimeAdapter:
    from .runtime import HuggingFaceRuntime

    return HuggingFaceRuntime(socket, on_event=on_event)


register_provider(ProviderDefinition("huggingface", "Hugging Face Speech-to-Speech", "core_engine", _huggingface_runtime))
# This provider is assembled inside the media service from the agent's selected
# STT, LLM, and TTS stages; it does not connect to an external WebSocket host.
register_provider(ProviderDefinition("chiefvoice-managed", "ChiefVoice managed CPU runtime", "core_engine"))


def runtime_provider(provider_id: str) -> ProviderDefinition:
    provider = get_provider(provider_id)
    if not provider or provider.kind != "core_engine":
        raise ValueError("Unknown or unavailable agent runtime provider")
    return provider
