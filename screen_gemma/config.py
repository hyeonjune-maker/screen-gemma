from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from typing import Any


APP_NAME = "ScreenGemma"


LANGUAGE_NAMES = {
    "ar": "Arabic",
    "bg": "Bulgarian",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "fi": "Finnish",
    "fr": "French",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "nl": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sv": "Swedish",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "vi": "Vietnamese",
    "zh": "Chinese",
}


def language_name(code: str) -> str:
    base = code.replace("_", "-").split("-")[0].lower().strip()
    return LANGUAGE_NAMES.get(base, code)


def default_settings_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME / "settings.json"
    return Path.home() / f".{APP_NAME.lower()}" / "settings.json"


@dataclass(slots=True)
class AppConfig:
    source_lang_code: str = "ja"
    target_lang_code: str = "ko"
    ocr_lang_code: str = "ja-JP"
    mode: str = "ocr"
    backend: str = "ollama"
    region: tuple[int, int, int, int] | None = None
    interval_ms: int = 500
    max_new_tokens: int = 220
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    transformers_model: str = "google/translategemma-4b-it"
    show_source_preview: bool = True

    @property
    def source_lang_name(self) -> str:
        return language_name(self.source_lang_code)

    @property
    def target_lang_name(self) -> str:
        return language_name(self.target_lang_code)

    def to_jsonable(self) -> dict[str, Any]:
        data = asdict(self)
        if self.region is not None:
            data["region"] = list(self.region)
        return data

    @classmethod
    def from_jsonable(cls, data: dict[str, Any]) -> "AppConfig":
        clean: dict[str, Any] = {}
        fields = set(cls.__dataclass_fields__)
        for key, value in data.items():
            if key in fields:
                clean[key] = value
        if clean.get("region") is not None:
            region = clean["region"]
            if isinstance(region, list) and len(region) == 4:
                clean["region"] = tuple(int(v) for v in region)
        return cls(**clean)


def load_config(path: Path | None = None) -> AppConfig:
    settings_path = path or default_settings_path()
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return AppConfig()
    except (json.JSONDecodeError, OSError):
        return AppConfig()
    if not isinstance(data, dict):
        return AppConfig()
    return AppConfig.from_jsonable(data)


def save_config(config: AppConfig, path: Path | None = None) -> None:
    settings_path = path or default_settings_path()
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(config.to_jsonable(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
