"""Provider catalog for independently configurable agent pipeline stages."""

STAGES = ("stt", "tts", "llm")

STAGE_PROVIDERS: dict[str, tuple[dict, ...]] = {
    "stt": (
        {"id": "sarvam", "label": "Sarvam", "models": ("saaras:v4",)},
        {"id": "gcp", "label": "Google Cloud (GCP)",
         "models": ("chirp_3", "latest_long", "latest_short", "telephony", "telephony_short")},
        {"id": "sherpa", "label": "Sherpa ONNX (self-hosted)",
         "models": ("indicconformer-ta-ctc-int8", "parakeet-tdt-ctc-110m-en-int8")},
    ),
    "tts": (
        {"id": "sarvam", "label": "Sarvam", "models": ("bulbul:v4-flash", "bulbul:v3")},
        {"id": "gcp", "label": "Google Cloud (GCP)",
         "models": ("en-US-Chirp3-HD-Charon", "en-US-Chirp3-HD-Leda", "en-US-Neural2-A", "en-US-Studio-O")},
        {"id": "chiefvoice", "label": "ChiefVoice Indic (self-hosted)",
         "models": ("chiefvoice-indic-onnx-v1",)},
    ),
    "llm": (
        {"id": "sarvam", "label": "Sarvam",
         "models": ("sarvam-105b-conversations", "sarvam-105b", "glm5.3", "glm5.3-flash", "gemma4")},
        {"id": "gcp", "label": "Google Cloud (GCP)",
         "models": ("gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite")},
    ),
}

DEFAULT_MODELS = {
    "stt": {"sarvam": "saaras:v4", "gcp": "chirp_3", "sherpa": "indicconformer-ta-ctc-int8"},
    "tts": {"sarvam": "bulbul:v4-flash", "gcp": "en-US-Chirp3-HD-Charon",
            "chiefvoice": "chiefvoice-indic-onnx-v1"},
    "llm": {"sarvam": "sarvam-105b-conversations", "gcp": "gemini-3.8-flash"},
}


def validate_stage_provider(stage: str, provider_id: str) -> bool:
    return any(provider["id"] == provider_id for provider in STAGE_PROVIDERS.get(stage, ()))


def stage_catalog() -> dict[str, list[dict[str, str]]]:
    return {stage: [{**provider, "models": list(provider["models"])} for provider in providers]
            for stage, providers in STAGE_PROVIDERS.items()}


def default_stage_model(stage: str, provider_id: str) -> str:
    return DEFAULT_MODELS.get(stage, {}).get(provider_id, "")
