"""Provider catalog for independently configurable agent pipeline stages."""

import re
import unicodedata
from collections.abc import Callable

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
    "llm": {"sarvam": "sarvam-105b-conversations", "gcp": "gemini-3.5-flash-lite"},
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
CHIEFVOICE_MODEL_LANGUAGES = {
    # Initial capabilities are seeded into the admin-managed catalog at startup;
    # subsequent availability is controlled by that persisted catalog.
    "chiefvoice-indic-onnx-v1": (
        "en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN",
        "mr-IN", "gu-IN", "pa-IN", "od-IN", "as-IN",
    ),
}
SARVAM_STT_LANGUAGES = tuple(SARVAM_LANGUAGES)
GCP_STT_LANGUAGES = ("en-US", "ta-IN", "hi-IN", "te-IN", "kn-IN", "ml-IN", "bn-IN", "mr-IN",
                     "gu-IN", "pa-IN", "od-IN")
GCP_STT_MODELS = ("chirp_3", "latest_long", "latest_short", "telephony", "telephony_short")
GCP_CHIRP3_LANGUAGE_CODES = (
    "ar-XA", "bn-IN", "bg-BG", "yue-HK", "hr-HR", "cs-CZ", "da-DK", "nl-BE", "nl-NL",
    "en-AU", "en-IN", "en-GB", "en-US", "et-EE", "fi-FI", "fr-CA", "fr-FR", "de-DE",
    "el-GR", "gu-IN", "he-IL", "hi-IN", "hu-HU", "id-ID", "it-IT", "ja-JP", "kn-IN",
    "ko-KR", "lv-LV", "lt-LT", "ml-IN", "cmn-CN", "mr-IN", "nb-NO", "pl-PL", "pt-BR",
    "pa-IN", "ro-RO", "ru-RU", "sr-RS", "sk-SK", "sl-SI", "es-ES", "es-US", "sw-KE",
    "sv-SE", "ta-IN", "te-IN", "th-TH", "tr-TR", "uk-UA", "ur-IN", "vi-VN",
)
GCP_TTS_MODEL_LANGUAGES = {
    "en-US-Chirp3-HD-Charon": GCP_CHIRP3_LANGUAGE_CODES,
    "en-US-Chirp3-HD-Leda": GCP_CHIRP3_LANGUAGE_CODES,
    "en-US-Neural2-A": ("en-US",),
    "en-US-Studio-O": ("en-US",),
}
SHERPA_STT_MODEL_LANGUAGES = {
    "indicconformer-ta-ctc-int8": ("ta-IN",),
    "parakeet-tdt-ctc-110m-en-int8": ("en-US",),
}
STAGE_MODEL_LANGUAGES: dict[tuple[str, str, str], tuple[str, ...]] = {
    ("stt", "sarvam", "saaras:v4"): SARVAM_STT_LANGUAGES,
    ("stt", "sherpa", "indicconformer-ta-ctc-int8"): SHERPA_STT_MODEL_LANGUAGES["indicconformer-ta-ctc-int8"],
    ("stt", "sherpa", "parakeet-tdt-ctc-110m-en-int8"): SHERPA_STT_MODEL_LANGUAGES["parakeet-tdt-ctc-110m-en-int8"],
    ("tts", "sarvam", "bulbul:v4-flash"): tuple(SARVAM_LANGUAGES),
    ("tts", "sarvam", "bulbul:v3"): tuple(SARVAM_LANGUAGES),
    ("tts", "chiefvoice", "chiefvoice-indic-onnx-v1"): CHIEFVOICE_MODEL_LANGUAGES["chiefvoice-indic-onnx-v1"],
}
for _model in GCP_STT_MODELS:
    STAGE_MODEL_LANGUAGES[("stt", "gcp", _model)] = GCP_STT_LANGUAGES
for _model, _languages in GCP_TTS_MODEL_LANGUAGES.items():
    STAGE_MODEL_LANGUAGES[("tts", "gcp", _model)] = _languages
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


def normalize_language_code(value: str) -> str:
    """Normalize a language name or locale to its base language code."""
    normalized = value.strip().lower().replace("_", "-")
    names = {
        "english": "en", "hindi": "hi", "bengali": "bn", "tamil": "ta", "telugu": "te",
        "kannada": "kn", "malayalam": "ml", "marathi": "mr", "gujarati": "gu",
        "punjabi": "pa", "odia": "or", "oriya": "or", "assamese": "as",
        "urdu": "ur", "arabic": "ar", "spanish": "es", "french": "fr", "german": "de",
        "portuguese": "pt", "japanese": "ja", "korean": "ko", "chinese": "zh",
    }
    code = names.get(normalized, normalized.split("-", 1)[0])
    return "or" if code == "od" else code


def language_codes(value: object) -> tuple[str, ...]:
    """Normalize the configured agent language labels/locales to base codes."""
    values = [value] if isinstance(value, str) else value if isinstance(value, (list, tuple)) else []
    normalized = tuple(dict.fromkeys(
        normalize_language_code(item) for item in values if isinstance(item, str) and item.strip()
    ))
    return normalized or ("en",)


def select_tts_language(text: str, supported: tuple[str, ...] | list[str]) -> str:
    """Choose the provider locale matching the response script, preserving its locale."""
    locales = tuple(supported)
    if not locales:
        return "en"
    by_language = {normalize_language_code(locale): locale for locale in locales}
    if "ta" in by_language and any("\u0b80" <= char <= "\u0bff" for char in text):
        return by_language["ta"]
    if "en" in by_language and any(char.isascii() and char.isalpha() for char in text):
        return by_language["en"]
    return locales[0]


def language_label(value: str) -> str:
    exact = {
        "en-US": "English (United States)", "en-IN": "English (India)",
        "hi-IN": "Hindi", "bn-IN": "Bengali", "ta-IN": "Tamil", "te-IN": "Telugu",
        "kn-IN": "Kannada", "ml-IN": "Malayalam", "mr-IN": "Marathi", "gu-IN": "Gujarati",
        "pa-IN": "Punjabi", "od-IN": "Odia", "as-IN": "Assamese",
        "ar-XA": "Arabic", "bg-BG": "Bulgarian", "yue-HK": "Chinese (Hong Kong)",
        "hr-HR": "Croatian", "cs-CZ": "Czech", "da-DK": "Danish", "nl-BE": "Dutch (Belgium)",
        "nl-NL": "Dutch (Netherlands)", "en-AU": "English (Australia)", "en-GB": "English (United Kingdom)",
        "et-EE": "Estonian", "fi-FI": "Finnish", "fr-CA": "French (Canada)", "fr-FR": "French (France)",
        "de-DE": "German", "el-GR": "Greek", "he-IL": "Hebrew", "hu-HU": "Hungarian",
        "id-ID": "Indonesian", "it-IT": "Italian", "ja-JP": "Japanese", "ko-KR": "Korean",
        "lv-LV": "Latvian", "lt-LT": "Lithuanian", "cmn-CN": "Mandarin Chinese",
        "nb-NO": "Norwegian Bokmål", "pl-PL": "Polish", "pt-BR": "Portuguese (Brazil)",
        "ro-RO": "Romanian", "ru-RU": "Russian", "sr-RS": "Serbian", "sk-SK": "Slovak",
        "sl-SI": "Slovenian", "es-ES": "Spanish (Spain)", "es-US": "Spanish (United States)",
        "sw-KE": "Swahili", "sv-SE": "Swedish", "th-TH": "Thai", "tr-TR": "Turkish",
        "uk-UA": "Ukrainian", "ur-IN": "Urdu (India)", "vi-VN": "Vietnamese",
    }
    if value in exact:
        return exact[value]
    return {"en": "English", "hi": "Hindi", "bn": "Bengali", "ta": "Tamil", "te": "Telugu",
            "kn": "Kannada", "ml": "Malayalam", "mr": "Marathi", "gu": "Gujarati",
            "pa": "Punjabi", "or": "Odia", "as": "Assamese"}.get(normalize_language_code(value), value)


def stage_model_languages(stage: str, provider_id: str, model_id: str) -> tuple[str, ...] | None:
    """Return declared model languages, or None when capabilities are not registered."""
    return STAGE_MODEL_LANGUAGES.get((stage.strip().lower(), provider_id.strip().lower(), model_id.strip()))


def agent_model_languages(model_languages: tuple[str, ...] | None,
                          agent_languages: tuple[str, ...] | list[str]) -> tuple[str, ...] | None:
    """Intersect model locales with the languages selected on one agent."""
    if model_languages is None:
        return None
    selected = set(language_codes(agent_languages))
    return tuple(locale for locale in model_languages if normalize_language_code(locale) in selected)


def register_stage_model_languages(stage: str, provider_id: str, model_id: str,
                                   languages: tuple[str, ...] | list[str]) -> None:
    """Register explicit language capabilities for one speech model.

    A speech model must declare its language locales before the model can be
    assigned to an agent. This keeps runtime validation and UI choices aligned.
    """
    stage_key, provider_key, model_key = stage.strip().lower(), provider_id.strip().lower(), model_id.strip()
    normalized = tuple(dict.fromkeys(language.strip() for language in languages if isinstance(language, str) and language.strip()))
    if (stage_key not in {"stt", "tts"} or not provider_key or not model_key or not normalized
            or any(not re.fullmatch(r"[a-z]{2,3}(?:-[A-Z]{2})?", language) for language in normalized)):
        raise ValueError("Speech model capabilities require a stage, provider, model, and supported languages")
    key = (stage_key, provider_key, model_key)
    if key in STAGE_MODEL_LANGUAGES:
        raise ValueError(f"Language capabilities are already registered for {stage_key} {provider_key} {model_key}")
    STAGE_MODEL_LANGUAGES[key] = normalized


def unsupported_agent_languages(stage: str, provider_id: str, model_id: str,
                                languages: list[str] | tuple[str, ...]) -> list[str]:
    """List selected languages that a registered speech model cannot handle."""
    supported = stage_model_languages(stage, provider_id, model_id)
    if supported is None:
        return []
    supported_codes = {normalize_language_code(item) for item in supported}
    return [language for language in languages if normalize_language_code(language) not in supported_codes]


def unsupported_text_scripts(text: str, supported_languages: tuple[str, ...] | list[str]) -> list[str]:
    """Return alphabetic scripts present in text but absent from a model's capabilities."""
    script_by_language = {
        "en": "Latin", "hi": "Devanagari", "mr": "Devanagari", "ne": "Devanagari",
        "bn": "Bengali", "as": "Bengali", "ta": "Tamil", "te": "Telugu", "kn": "Kannada",
        "ml": "Malayalam", "gu": "Gujarati", "pa": "Gurmukhi", "or": "Oriya", "ur": "Arabic",
        "ar": "Arabic", "es": "Latin", "fr": "Latin", "de": "Latin", "pt": "Latin",
    }
    allowed = {script_by_language.get(normalize_language_code(language)) for language in supported_languages}
    allowed.discard(None)
    found: set[str] = set()
    for char in text:
        if not char.isalpha():
            continue
        name = unicodedata.name(char, "")
        script = next((known for known in {
            "Latin", "Devanagari", "Bengali", "Tamil", "Telugu", "Kannada", "Malayalam",
            "Gujarati", "Gurmukhi", "Oriya", "Arabic",
        } if name.startswith(known.upper() + " ")), "Other")
        if script not in allowed:
            found.add(script)
    return sorted(found)


_TAMIL_LETTER_NAMES = (
    "ஏ", "பி", "சி", "டி", "ஈ", "எஃப்", "ஜி", "எச்", "ஐ", "ஜே", "கே", "எல்", "எம்",
    "என்", "ஓ", "பி", "க்யூ", "ஆர்", "எஸ்", "டி", "யூ", "வி", "டபிள்யூ", "எக்ஸ்", "வை", "இசட்",
)
_TAMIL_ENGLISH_PRONUNCIATIONS = {"live": "லைவ்"}


def render_mixed_tamil_for_tts(text: str, languages: tuple[str, ...] | list[str]) -> str:
    """Preserve Latin terms in a Tamil reply by writing their sounds in Tamil."""
    if (not any(normalize_language_code(language) == "ta" for language in languages)
            or unsupported_text_scripts(text, languages) != ["Latin"]
            or not re.search(r"[\u0B85-\u0BB9]", text)):
        return text

    def pronounce(match: re.Match[str]) -> str:
        word = match.group().lower()
        known = _TAMIL_ENGLISH_PRONUNCIATIONS.get(word)
        return known or " ".join(_TAMIL_LETTER_NAMES[ord(letter) - ord("a")] for letter in word)

    return re.sub(r"[A-Za-z]+", pronounce, text)


TTS_RECOVERY_PHRASES: dict[str, tuple[str, str]] = {
    "en": ("Sorry, I had trouble responding. Please say that again.", "Thank you. Have a nice day."),
    "bn": ("দুঃখিত। দয়া করে আবার বলুন।", "ধন্যবাদ। আপনার দিন ভালো কাটুক।"),
    "gu": ("માફ કરશો. કૃપા કરીને ફરીથી કહો.", "આભાર. તમારો દિવસ શુભ રહે."),
    "hi": ("क्षमा करें। कृपया फिर से कहें।", "धन्यवाद। आपका दिन शुभ हो।"),
    "kn": ("ಕ್ಷಮಿಸಿ. ದಯವಿಟ್ಟು ಮತ್ತೆ ಹೇಳಿ.", "ಧನ್ಯವಾದಗಳು. ನಿಮ್ಮ ದಿನ ಚೆನ್ನಾಗಿರಲಿ."),
    "ml": ("ക്ഷമിക്കണം. ദയവായി വീണ്ടും പറയൂ.", "നന്ദി. നിങ്ങളുടെ ദിവസം നല്ലതാകട്ടെ."),
    "mr": ("माफ करा. कृपया पुन्हा सांगा.", "धन्यवाद. तुमचा दिवस छान जावो."),
    "or": ("କ୍ଷମା କରନ୍ତୁ। ଦୟାକରି ପୁଣି କୁହନ୍ତୁ।", "ଧନ୍ୟବାଦ। ଆପଣଙ୍କ ଦିନ ଭଲ କଟୁ।"),
    "pa": ("ਮਾਫ਼ ਕਰਨਾ। ਕਿਰਪਾ ਕਰਕੇ ਦੁਬਾਰਾ ਕਹੋ।", "ਧੰਨਵਾਦ। ਤੁਹਾਡਾ ਦਿਨ ਚੰਗਾ ਰਹੇ।"),
    "ta": ("மன்னிக்கவும். தயவுசெய்து மீண்டும் சொல்லுங்கள்.", "நன்றி. இனிய நாளாகட்டும்."),
    "te": ("క్షమించండి. దయచేసి మళ్లీ చెప్పండి.", "ధన్యవాదాలు. మీ రోజు బాగుండాలి."),
}


def register_tts_recovery_phrases(language: str, *, retry: str, goodbye: str) -> None:
    """Register native-script recovery text alongside a speech model's language support."""
    code = normalize_language_code(language)
    if code not in {normalize_language_code(item) for item in SARVAM_LANGUAGE_LABELS}:
        raise ValueError("Recovery phrases need a language in the platform speech language catalog")
    if not retry.strip() or not goodbye.strip():
        raise ValueError("Speech recovery phrases cannot be empty")
    TTS_RECOVERY_PHRASES[code] = (retry.strip(), goodbye.strip())


def tts_recovery_text(supported_languages: tuple[str, ...] | list[str], *, goodbye: bool = False) -> str | None:
    """Return a brief recovery phrase for the first supported registered language."""
    for language in supported_languages:
        phrase = TTS_RECOVERY_PHRASES.get(normalize_language_code(language))
        if phrase:
            return phrase[1 if goodbye else 0]
    return None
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


TTS_VOICE_CATALOG: dict[tuple[str, str], tuple[dict, ...]] = {}
TTS_VOICE_RESOLVERS: dict[tuple[str, str], Callable[[str], dict | None]] = {}
TTS_DEFAULT_VOICES: dict[tuple[str, str], str] = {}


def register_tts_voice_catalog(provider_id: str, model_id: str, voices: list[dict] | tuple[dict, ...], *,
                               default_voice_id: str, voice_resolver: Callable[[str], dict | None] | None = None) -> None:
    """Register model voices and an optional provider-specific voice-ID resolver."""
    key = (provider_id.strip().lower(), model_id.strip())
    entries = tuple(dict(voice) for voice in voices)
    voice_ids = [voice.get("id") for voice in entries]
    if (not all(key) or not entries or any(not isinstance(voice_id, str) or not voice_id for voice_id in voice_ids)
            or len(set(voice_ids)) != len(voice_ids)):
        raise ValueError("A TTS voice catalog needs a provider, model, and unique voice IDs")
    if key in TTS_VOICE_CATALOG:
        raise ValueError(f"TTS voices are already registered for {key[0]} model {key[1]}")
    if default_voice_id not in voice_ids:
        raise ValueError("The default TTS voice must be present in its model catalog")
    model_languages = stage_model_languages("tts", key[0], key[1])
    if model_languages is None:
        raise ValueError("Register the TTS model's supported locales before registering its voices")
    model_language_codes = {normalize_language_code(language) for language in model_languages}
    for voice in entries:
        voice_languages = voice.get("languages")
        if (not isinstance(voice_languages, list) or not voice_languages
                or not all(isinstance(language, str) for language in voice_languages)
                or any(normalize_language_code(language) not in model_language_codes for language in voice_languages)):
            raise ValueError("Each registered TTS voice must declare supported model languages")
    TTS_VOICE_CATALOG[key] = entries
    TTS_DEFAULT_VOICES[key] = default_voice_id
    if voice_resolver is not None:
        TTS_VOICE_RESOLVERS[key] = voice_resolver


def _sarvam_v4_voice_options() -> list[dict]:
    return [{
        "id": voice, "label": label, "name": label.split(" · ", 1)[0],
        "gender": _voice_gender(voice), "languages": _sarvam_v4_voice_languages(voice),
        "recommended_languages": _sarvam_v4_recommended_languages(voice),
        "persona_language": label.split(" · ")[1], "purpose": label.split(" · ")[-1],
        "style": label.split(" · ")[-1],
    } for voice, label in SARVAM_V4_VOICES]


def _sarvam_v4_voice_resolver(voice_id: str) -> dict | None:
    match = re.fullmatch(r"([a-z]+)_([a-z]+)_([a-z]+(?:_[a-z]+)*)", voice_id)
    if not match or match.group(2) not in SARVAM_V4_LANGUAGE_TAGS:
        return None
    purpose = match.group(3).replace("_", " ").title()
    return {
        "id": voice_id, "label": voice_id.replace("_", " · ").title(), "name": match.group(1).title(),
        "gender": SARVAM_VOICE_GENDERS.get(match.group(1), "unspecified"),
        "languages": _sarvam_v4_voice_languages(voice_id),
        "recommended_languages": _sarvam_v4_recommended_languages(voice_id),
        "persona_language": match.group(2), "purpose": purpose, "style": purpose,
    }


def _sarvam_v3_voice_options() -> list[dict]:
    return [{
        "id": voice, "label": label, "name": label.split(" · ", 1)[0],
        "gender": _voice_gender(voice, label), "languages": list(SARVAM_LANGUAGES),
        "purpose": "Dramatic" if "Dramatic" in label else "General",
        "style": "Dramatic" if "Dramatic" in label else "",
    } for voice, label in SARVAM_V3_VOICES]


def _gcp_voice_options(model_id: str) -> list[dict]:
    match = re.match(r"^([a-z]{2,3}-[A-Z]{2})-", model_id)
    language = match.group(1) if match else "en-US"
    provider_voice_name = model_id.removeprefix(language + "-")
    voice_name = provider_voice_name.rsplit("-", 1)[-1]
    known_gender = {"Charon": "male", "Leda": "female", "A": "male", "O": "female"}
    gender = known_gender.get(voice_name, "unspecified")
    languages = list(GCP_CHIRP3_LANGUAGE_CODES) if "-Chirp3-HD-" in model_id else [language]
    return [{"id": model_id, "label": f"{voice_name} · {gender.title()}", "name": voice_name,
             "gender": gender, "languages": languages, "recommended_languages": languages,
             "purpose": "General", "style": provider_voice_name.rsplit("-", 1)[0]}]


def _chiefvoice_voice_options(model_id: str) -> list[dict]:
    languages = list(stage_model_languages("tts", "chiefvoice", model_id) or ())
    return [{"id": voice, "label": f"{voice.title()} · ChiefVoice Indic", "name": voice.title(),
             "gender": voice, "languages": languages, "purpose": "General", "style": "Indic"}
            for voice in ("female", "male")]


register_tts_voice_catalog("sarvam", "bulbul:v4-flash", _sarvam_v4_voice_options(),
                           default_voice_id=SARVAM_V4_VOICES[0][0], voice_resolver=_sarvam_v4_voice_resolver)
register_tts_voice_catalog("sarvam", "bulbul:v3", _sarvam_v3_voice_options(), default_voice_id="shubh")
for _voice_model in GCP_TTS_MODEL_LANGUAGES:
    register_tts_voice_catalog("gcp", _voice_model, _gcp_voice_options(_voice_model), default_voice_id=_voice_model)
for _voice_model in CHIEFVOICE_MODEL_LANGUAGES:
    register_tts_voice_catalog("chiefvoice", _voice_model, _chiefvoice_voice_options(_voice_model),
                               default_voice_id="female")


def tts_voice_options(provider_id: str, model_id: str) -> list[dict]:
    """Return voice IDs supported by an active TTS model for configuration and preview."""
    return [dict(voice) for voice in TTS_VOICE_CATALOG.get((provider_id.lower(), model_id), ())]


def default_tts_voice(provider_id: str, model_id: str) -> str:
    return TTS_DEFAULT_VOICES.get((provider_id.lower(), model_id), "")


def valid_tts_voice_id(provider_id: str, model_id: str, voice_id: str) -> bool:
    """Validate a voice against a static model catalog or its provider ID format."""
    key = (provider_id.lower(), model_id)
    if any(option["id"] == voice_id for option in TTS_VOICE_CATALOG.get(key, ())):
        return True
    resolver = TTS_VOICE_RESOLVERS.get(key)
    return bool(resolver and resolver(voice_id))


def tts_voice_languages(provider_id: str, model_id: str, voice_id: str) -> list[str]:
    key = (provider_id.lower(), model_id)
    for option in TTS_VOICE_CATALOG.get(key, ()):
        if option["id"] == voice_id:
            return list(option["languages"])
    resolver = TTS_VOICE_RESOLVERS.get(key)
    resolved = resolver(voice_id) if resolver else None
    return list(resolved.get("languages", [])) if isinstance(resolved, dict) else []


def tts_language_options(provider_id: str, model_id: str) -> list[dict[str, str]]:
    """Provider-neutral language options owned by the backend TTS model catalog."""
    codes = stage_model_languages("tts", provider_id, model_id) or ()
    return [{"code": code, "label": language_label(code)} for code in codes]


def stt_language_options(provider_id: str, model_id: str) -> list[dict[str, str]]:
    """Model-specific STT language catalog using the same language contract as TTS."""
    codes = stage_model_languages("stt", provider_id, model_id) or ()
    return [{"code": code, "label": language_label(code)} for code in codes]


def validate_stage_provider(stage: str, provider_id: str) -> bool:
    return any(provider["id"] == provider_id for provider in STAGE_PROVIDERS.get(stage, ()))


def stage_catalog() -> dict[str, list[dict[str, str]]]:
    return {stage: [{**provider, "models": list(provider["models"])} for provider in providers]
            for stage, providers in STAGE_PROVIDERS.items()}


def default_stage_model(stage: str, provider_id: str) -> str:
    return DEFAULT_MODELS.get(stage, {}).get(provider_id, "")
