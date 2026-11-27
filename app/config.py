import os
from pathlib import Path
from dotenv import dotenv_values, set_key

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
OUTPUTS_DIR = DATA_DIR / "outputs"
STATIC_DIR = BASE_DIR / "static"
ENV_PATH = BASE_DIR / ".env"

for _d in (DATA_DIR, UPLOADS_DIR, OUTPUTS_DIR, STATIC_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3.5-super-vl:free"

PRESET_NVIDIA_MODELS = [
    {
        "id": "nvidia/nemotron-3.5-super-vl:free",
        "name": "NVIDIA Nemotron 3.5 Super VL (Free)",
        "note": "Fast, strong reasoning & hook analysis (free tier on OpenRouter)",
    },
    {
        "id": "nvidia/nemotron-3-ultra-550b-a55b:free",
        "name": "NVIDIA Nemotron 3 Ultra 550B (Free)",
        "note": "Flagship NVIDIA reasoning model on OpenRouter",
    },
    {
        "id": "nvidia/nemotron-3.5-lightning:free",
        "name": "NVIDIA Nemotron 3.5 Lightning (Free)",
        "note": "Ultra-low latency NVIDIA model",
    },
    {
        "id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "name": "NVIDIA Nemotron 3 Nano Omni 30B (Free)",
        "note": "Compact efficient reasoning model",
    },
]


def load_saved_config() -> dict:
    env_vals = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    api_key = env_vals.get("OPENROUTER_API_KEY") or os.getenv("OPENROUTER_API_KEY", "")
    model_id = env_vals.get("OPENROUTER_MODEL") or os.getenv(
        "OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL
    )
    return {
        "api_key": api_key.strip(),
        "model_id": model_id.strip() or DEFAULT_OPENROUTER_MODEL,
    }


def mask_api_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "*" * len(key)
    return f"{key[:6]}...{key[-4:]}"


def save_config(api_key: str | None = None, model_id: str | None = None) -> dict:
    if not ENV_PATH.exists():
        ENV_PATH.write_text("", encoding="utf-8")
    if api_key is not None:
        set_key(str(ENV_PATH), "OPENROUTER_API_KEY", api_key.strip())
    if model_id is not None and model_id.strip():
        set_key(str(ENV_PATH), "OPENROUTER_MODEL", model_id.strip())
    return load_saved_config()
