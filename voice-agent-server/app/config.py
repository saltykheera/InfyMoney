import os
from pathlib import Path
from dotenv import load_dotenv

# Load local .env first, then fallback to monorepo root .env if present
_BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(_BASE_DIR / ".env", override=False)
load_dotenv(_BASE_DIR.parent / ".env", override=False)


class Settings:
    SARVAM_API_KEY: str = os.getenv("SARVAM_API_KEY", "")
    SARVAM_LLM_BASE_URL: str = os.getenv("SARVAM_LLM_BASE_URL", "https://api.sarvam.ai/v2")
    SARVAM_LLM_MODEL: str = os.getenv("SARVAM_LLM_MODEL", "sarvam-105b")
    SARVAM_REASONING_EFFORT: str = os.getenv("SARVAM_REASONING_EFFORT", "none")
    SARVAM_STT_MODEL: str = os.getenv("SARVAM_STT_MODEL", "saaras:v4")
    SARVAM_TTS_MODEL: str = os.getenv("SARVAM_TTS_MODEL", "bulbul:v4-flash")
    SARVAM_TTS_VOICE: str = os.getenv("SARVAM_TTS_VOICE", "sunny_enhi_customer")
    SARVAM_DEFAULT_LANGUAGE: str = os.getenv("SARVAM_DEFAULT_LANGUAGE", "en-IN")
    SARVAM_TTS_SAMPLE_RATE: int = int(os.getenv("SARVAM_TTS_SAMPLE_RATE", "24000"))
    SARVAM_STT_SAMPLE_RATE: int = int(os.getenv("SARVAM_STT_SAMPLE_RATE", "16000"))

    MONEY_API_URL: str = os.getenv("MONEY_API_URL", "http://localhost:8080").rstrip("/")
    MONEY_API_TOKEN: str = os.getenv("MONEY_API_TOKEN", "dev-paisa-token")

    CORS_ORIGINS: list[str] = [
        o.strip()
        for o in os.getenv(
            "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
        ).split(",")
        if o.strip()
    ]


# Voice personas verified from Sarvam docs for bulbul:v4-flash
DEFAULT_VOICES_BY_LANG: dict[str, str] = {
    "en-IN": "sunny_enhi_customer",
    "hi-IN": "sunny_enhi_customer",
    "ta-IN": "gokul_ta_narration",
    "te-IN": "sunny_enhi_customer",
    "bn-IN": "sunny_enhi_customer",
    "gu-IN": "sunny_enhi_customer",
    "kn-IN": "sunny_enhi_customer",
    "ml-IN": "sunny_enhi_customer",
    "mr-IN": "sunny_enhi_customer",
    "pa-IN": "sunny_enhi_customer",
    "od-IN": "sunny_enhi_customer",
}

settings = Settings()
