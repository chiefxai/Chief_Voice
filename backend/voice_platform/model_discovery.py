"""Provider model-list adapters for the platform model catalog."""

from __future__ import annotations

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ModelDiscoveryError(ValueError):
    """A safe, user-facing model-discovery error."""


class ModelDiscoveryUnsupported(ModelDiscoveryError):
    """The provider does not publish a model-list endpoint we can query."""


_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}\Z")
_MODEL_ENDPOINTS: dict[tuple[str, str], str] = {
    # Sarvam documents this endpoint as a public list of Token Factory models.
    ("llm", "sarvam"): "https://api.sarvam.ai/v2/models",
}


def supports_model_discovery(stage: str, provider_id: str) -> bool:
    return (stage.strip().lower(), provider_id.strip().lower()) in _MODEL_ENDPOINTS


def _supports_chat(item: dict) -> bool:
    values: list[str] = []
    for key in ("endpoints", "supported_endpoints", "capabilities"):
        field = item.get(key)
        if isinstance(field, str):
            values.append(field.lower())
        elif isinstance(field, list):
            values.extend(str(value).lower() for value in field)
        elif isinstance(field, dict):
            values.extend(str(value).lower() for value in field.keys())
            values.extend(str(value).lower() for value in field.values())
    return any("chat" in value or "responses" in value for value in values)


def _sarvam_model_ids() -> list[str]:
    request = Request(_MODEL_ENDPOINTS[("llm", "sarvam")], headers={
        "Accept": "application/json",
        "User-Agent": "ChiefVoice-Platform-Model-Discovery/1.0",
    })
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read(1_000_001)
    except HTTPError as exc:
        raise ModelDiscoveryError(f"Sarvam's model endpoint returned HTTP {exc.code}.") from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise ModelDiscoveryError("Could not reach Sarvam's model-list endpoint. Try again shortly.") from exc
    if len(raw) > 1_000_000:
        raise ModelDiscoveryError("Sarvam's model-list response exceeded the 1 MB limit.")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelDiscoveryError("Sarvam returned an invalid model-list response.") from exc

    entries = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise ModelDiscoveryError("Sarvam's model-list response did not contain a model list.")
    model_ids = []
    for item in entries:
        if not isinstance(item, dict) or not _supports_chat(item):
            continue
        model_id = item.get("id") or item.get("model_id") or item.get("name")
        if isinstance(model_id, str) and _MODEL_ID.fullmatch(model_id):
            model_ids.append(model_id)
    if not model_ids:
        raise ModelDiscoveryError("The endpoint returned no chat models available for this provider.")
    return sorted(set(model_ids), key=str.casefold)


_DISCOVERY_ADAPTERS = {("llm", "sarvam"): _sarvam_model_ids}


def discover_models(stage: str, provider_id: str) -> list[str]:
    key = (stage.strip().lower(), provider_id.strip().lower())
    adapter = _DISCOVERY_ADAPTERS.get(key)
    if adapter is None:
        raise ModelDiscoveryUnsupported(
            "This provider does not expose a model-list endpoint. Manage its supported models in the platform catalog."
        )
    return adapter()
