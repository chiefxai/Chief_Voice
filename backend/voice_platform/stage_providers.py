"""Provider catalog for independently configurable agent pipeline stages."""

import re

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

SARVAM_LANGUAGES = ["en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN", "gu-IN", "pa-IN", "od-IN"]
SARVAM_V4_LANGUAGE_TAGS = {"en", "enhi", "hi", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te"}
SARVAM_LANGUAGE_LABELS = {
    "en-IN": "English (India)", "hi-IN": "Hindi", "bn-IN": "Bengali", "ta-IN": "Tamil",
    "te-IN": "Telugu", "kn-IN": "Kannada", "ml-IN": "Malayalam", "mr-IN": "Marathi",
    "gu-IN": "Gujarati", "pa-IN": "Punjabi", "od-IN": "Odia", "as-IN": "Assamese",
}
SARVAM_V4_RECOMMENDED_LANGUAGE_CODES = {
    "en": ("en-IN",), "enhi": ("en-IN", "hi-IN"), "hi": ("hi-IN",), "bn": ("bn-IN",),
    "gu": ("gu-IN",), "kn": ("kn-IN",), "ml": ("ml-IN",), "mr": ("mr-IN",),
    "or": ("od-IN",), "pa": ("pa-IN",), "ta": ("ta-IN",), "te": ("te-IN",),
}
CHIEFVOICE_LANGUAGES = ["en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN",
                        "gu-IN", "pa-IN", "od-IN", "as-IN"]
SARVAM_VOICE_GENDERS = {
    "shubh": "male", "aditya": "male", "rahul": "male", "rohan": "male", "amit": "male",
    "dev": "male", "ratan": "male", "varun": "male", "manan": "male", "sumit": "male",
    "kabir": "male", "aayan": "male", "ashutosh": "male", "advait": "male", "anand": "male",
    "tarun": "male", "sunny": "male", "mani": "male", "gokul": "male", "vijay": "male",
    "mohit": "male", "rehan": "male", "soham": "male", "ashok": "male", "sreejith": "male",
    "ritu": "female", "priya": "female", "neha": "female", "pooja": "female", "simran": "female",
    "kavya": "female", "ishita": "female", "shreya": "female", "roopa": "female", "tanya": "female",
    "shruti": "female", "suhani": "female", "kavitha": "female", "rupali": "female",
    "aparna": "female", "shalini": "female", "sanchita": "female", "ipsita": "female",
}
SARVAM_V3_VOICES = (
    ("shubh", "Shubh · Male"), ("aditya", "Aditya · Male"), ("rahul", "Rahul · Male"),
    ("rohan", "Rohan · Male"), ("amit", "Amit · Male"), ("dev", "Dev · Male"),
    ("ratan", "Ratan · Male"), ("varun", "Varun · Male · Dramatic"), ("manan", "Manan · Male"),
    ("sumit", "Sumit · Male"), ("kabir", "Kabir · Male"), ("aayan", "Aayan · Male"),
    ("ashutosh", "Ashutosh · Male"), ("advait", "Advait · Male"), ("anand", "Anand · Male"),
    ("tarun", "Tarun · Male"), ("sunny", "Sunny · Male"), ("mani", "Mani · Male"),
    ("gokul", "Gokul · Male"), ("vijay", "Vijay · Male"), ("mohit", "Mohit · Male"),
    ("rehan", "Rehan · Male"), ("soham", "Soham · Male"), ("ritu", "Ritu · Female"),
    ("priya", "Priya · Female"), ("neha", "Neha · Female"), ("pooja", "Pooja · Female"),
    ("simran", "Simran · Female"), ("kavya", "Kavya · Female"), ("ishita", "Ishita · Female"),
    ("shreya", "Shreya · Female"), ("roopa", "Roopa · Female"), ("tanya", "Tanya · Female"),
    ("shruti", "Shruti · Female"), ("suhani", "Suhani · Female"), ("kavitha", "Kavitha · Female"),
    ("rupali", "Rupali · Female"),
)


def _voice_gender(name: str, label: str = "") -> str:
    known = SARVAM_VOICE_GENDERS.get(name.lower())
    if known:
        return known
    for part in label.lower().split(" · "):
        if part in {"male", "female", "neutral"}:
            return part
    return "unspecified"


def _sarvam_v4_voice_languages(voice_id: str) -> list[str]:
    parts = voice_id.split("_")
    language_tag = parts[1] if len(parts) > 1 else ""
    # Bulbul v4's voice IDs include persona/language tags, while the model
    # accepts every supported language with any registered persona.
    return list(SARVAM_LANGUAGES) if language_tag in SARVAM_V4_LANGUAGE_TAGS else []


def _sarvam_v4_recommended_languages(voice_id: str) -> list[str]:
    """Return the language(s) named by the curated persona in a Bulbul v4 voice ID."""
    parts = voice_id.split("_")
    language_tag = parts[1] if len(parts) > 1 else ""
    return list(SARVAM_V4_RECOMMENDED_LANGUAGE_CODES.get(language_tag, ()))
SARVAM_V4_VOICES = (
    ("shubh_enhi_ads", "Shubh · English/Hindi · Ads"),
    ("shubh_enhi_companion", "Shubh · English/Hindi · Companion"),
    ("shubh_enhi_banking", "Shubh · English/Hindi · Banking"),
    ("shubh_hi_customer", "Shubh · Hindi · Customer support"),
    ("shubh_hi_ecomm", "Shubh · Hindi · E-commerce"),
    ("shubh_en_recovery", "Shubh · English · Recovery"),
    ("simran_enhi_customer", "Simran · English/Hindi · Customer"),
    ("simran_en_customer", "Simran · English · Customer"),
    ("simran_en_sales", "Simran · English · Sales"),
    ("simran_hi_recovery", "Simran · Hindi · Recovery"),
    ("ishita_enhi_customer", "Ishita · English/Hindi · Customer"),
    ("ishita_enhi_companion", "Ishita · English/Hindi · Companion"),
    ("ishita_hi_banking", "Ishita · Hindi · Banking"),
    ("ishita_hi_edtech", "Ishita · Hindi · Learning"),
    ("ratan_hi_latenight", "Ratan · Hindi · Late night"),
    ("ratan_hi_customer_expressive", "Ratan · Hindi · Customer"),
    ("ratan_hi_documentary", "Ratan · Hindi · Documentary"),
    ("rohan_en_recovery", "Rohan · English · Recovery"),
    ("dev_en_recovery", "Dev · English · Recovery"),
    ("dev_en_conversational", "Dev · English · Conversational"),
    ("sunny_enhi_customer", "Sunny · English/Hindi · Customer"),
    ("sunny_en_social", "Sunny · English · Social"),
    ("aparna_hi_customer", "Aparna · Hindi · Customer support"),
    ("aparna_en_edtech", "Aparna · English · Learning"),
    ("shalini_enhi_companion", "Shalini · English/Hindi · Companion"),
    ("sanchita_en_companion", "Sanchita · English · Companion"),
    ("roopa_hi_narration", "Roopa · Hindi · Narration"),
    ("roopa_hi_companion", "Roopa · Hindi · Companion"),
    ("ashok_hi_news", "Ashok · Hindi · News"),
    ("anand_hi_news", "Anand · Hindi · News"),
    ("anand_hi_documentary", "Anand · Hindi · Documentary"),
    ("ritu_hi_customer", "Ritu · Hindi · Customer"),
    ("ritu_hi_sales", "Ritu · Hindi · Sales"),
    ("ritu_hi_banking", "Ritu · Hindi · Banking"),
    ("ritu_hi_customer_warm", "Ritu · Hindi · Customer warm"),
    ("priya_hi_recovery", "Priya · Hindi · Recovery"),
    ("gokul_ta_narration", "Gokul · Tamil · Narration"),
    ("vijay_ta_narration", "Vijay · Tamil · Narration"),
    ("pooja_gu_conversational", "Pooja · Gujarati · Conversational"),
    ("pooja_te_conversation", "Pooja · Telugu · Conversation"),
    ("neha_en_customer", "Neha · English · Customer"),
    ("tarun_te_narration", "Tarun · Telugu · Narration"),
    ("kavitha_te_narration", "Kavitha · Telugu · Narration"),
    ("sreejith_ml_customer", "Sreejith · Malayalam · Customer"),
    ("ipsita_or_customer", "Ipsita · Odia · Customer"),
)


def tts_voice_options(provider_id: str, model_id: str) -> list[dict]:
    """Return voice IDs supported by an active TTS model for configuration and preview."""
    if provider_id == "sarvam" and model_id == "bulbul:v4-flash":
        return [{
            "id": voice, "label": label, "name": label.split(" · ", 1)[0],
            "gender": _voice_gender(voice), "languages": _sarvam_v4_voice_languages(voice),
            "recommended_languages": _sarvam_v4_recommended_languages(voice),
            "persona_language": label.split(" · ")[1],
            "purpose": label.split(" · ")[-1],
            "style": label.split(" · ")[-1],
        }
                for voice, label in SARVAM_V4_VOICES]
    if provider_id == "sarvam" and model_id == "bulbul:v3":
        return [{"id": voice, "label": label, "name": label.split(" · ", 1)[0],
                 "gender": _voice_gender(voice, label), "languages": list(SARVAM_LANGUAGES),
                 "purpose": "Dramatic" if "Dramatic" in label else "General",
                 "style": "Dramatic" if "Dramatic" in label else ""}
                for voice, label in SARVAM_V3_VOICES]
    if provider_id == "gcp":
        match = re.match(r"^([a-z]{2,3}-[A-Z]{2})-", model_id)
        language = match.group(1) if match else "en-US"
        provider_voice_name = model_id.removeprefix(language + "-")
        voice_name = provider_voice_name.rsplit("-", 1)[-1]
        known_gender = {"Charon": "male", "Leda": "female", "A": "male", "O": "female"}
        gender = known_gender.get(voice_name, "unspecified")
        return [{"id": model_id, "label": f"{voice_name} · {gender.title()}", "name": voice_name,
                 "gender": gender, "languages": [language], "recommended_languages": [language],
                 "purpose": "General", "style": provider_voice_name.rsplit("-", 1)[0]}]
    if provider_id == "chiefvoice":
        return [{"id": voice, "label": f"{voice.title()} · ChiefVoice Indic", "name": voice.title(),
                 "gender": voice, "languages": list(CHIEFVOICE_LANGUAGES), "purpose": "General", "style": "Indic"}
                for voice in ("female", "male")]
    return []


def default_tts_voice(provider_id: str, model_id: str) -> str:
    options = tts_voice_options(provider_id, model_id)
    if not options:
        return ""
    if provider_id == "sarvam" and model_id == "bulbul:v3":
        return "shubh"
    return str(options[0]["id"])


def valid_tts_voice_id(provider_id: str, model_id: str, voice_id: str) -> bool:
    """Validate a voice against a static model catalog or its provider ID format."""
    if any(option["id"] == voice_id for option in tts_voice_options(provider_id, model_id)):
        return True
    if provider_id == "sarvam" and model_id == "bulbul:v4-flash":
        match = re.fullmatch(r"[a-z]+_([a-z]+)_[a-z]+(?:_[a-z]+)*", voice_id)
        return bool(match and match.group(1) in SARVAM_V4_LANGUAGE_TAGS)
    return False


def tts_voice_languages(provider_id: str, model_id: str, voice_id: str) -> list[str]:
    for option in tts_voice_options(provider_id, model_id):
        if option["id"] == voice_id:
            return list(option["languages"])
    if valid_tts_voice_id(provider_id, model_id, voice_id):
        return _sarvam_v4_voice_languages(voice_id)
    return []


def tts_language_options(provider_id: str, model_id: str) -> list[dict[str, str]]:
    """Provider-neutral language options owned by the backend TTS model catalog."""
    if provider_id == "sarvam" and model_id in {"bulbul:v4-flash", "bulbul:v3"}:
        codes = SARVAM_LANGUAGES
    elif provider_id == "chiefvoice" and model_id == "chiefvoice-indic-onnx-v1":
        codes = CHIEFVOICE_LANGUAGES
    elif provider_id == "gcp":
        match = re.match(r"^([a-z]{2,3}-[A-Z]{2})-", model_id)
        codes = [match.group(1)] if match else []
    else:
        codes = []
    return [{"code": code, "label": SARVAM_LANGUAGE_LABELS.get(code, code)} for code in codes]


def validate_stage_provider(stage: str, provider_id: str) -> bool:
    return any(provider["id"] == provider_id for provider in STAGE_PROVIDERS.get(stage, ()))


def stage_catalog() -> dict[str, list[dict[str, str]]]:
    return {stage: [{**provider, "models": list(provider["models"])} for provider in providers]
            for stage, providers in STAGE_PROVIDERS.items()}


def default_stage_model(stage: str, provider_id: str) -> str:
    return DEFAULT_MODELS.get(stage, {}).get(provider_id, "")
