"""Settings, read from the .env file next to the project."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _list(name: str, default: str) -> list[str]:
    return [p.strip().lower() for p in _env(name, default).split(",") if p.strip()]


@dataclass
class ProviderSettings:
    name: str
    base_url: str
    api_key: str
    model: str
    enabled: bool


@dataclass
class Settings:
    providers: dict[str, ProviderSettings] = field(default_factory=dict)
    smart_order: list[str] = field(default_factory=list)
    fast_order: list[str] = field(default_factory=list)
    default_mode: str = "smart"
    owner_name: str = ""
    timezone: str = "UTC"
    web_token: str = ""
    host: str = "127.0.0.1"
    port: int = 8909
    telegram_token: str = ""
    telegram_owner_id: str = ""
    data_dir: Path = ROOT / "data"
    docs_dirs: list[Path] = field(default_factory=list)
    docs_semantic: bool = True
    calendar_urls: list[str] = field(default_factory=list)
    gmail_address: str = ""
    gmail_password: str = ""
    tavily_key: str = ""
    briefing_time: str = ""
    computer_control: bool = False
    all_drives: bool = True
    learn_from_chats: bool = True
    claude_daily: int = 50  # requests a day to Claude at most; the plan's limits are shared with the owner's own work
    backup_folder: Path | None = None  # a copy of the memory every day; None is off
    backup_second: Path | None = None  # one more, on a USB stick for example


def load_settings() -> Settings:
    def provider(name: str, url: str, key_var: str | None, model_var: str, model: str) -> ProviderSettings:
        key = _env(key_var) if key_var else ""
        enabled = bool(key) if key_var else _env("OLLAMA_ENABLED", "0") in ("1", "true", "yes")
        return ProviderSettings(name, url.rstrip("/"), key, _env(model_var, model), enabled)

    providers = {
        "gemini": provider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
                           "GEMINI_API_KEY", "GEMINI_MODEL",
                           "gemini-3-flash-preview,gemini-flash-latest,gemini-3.1-flash-lite,gemini-flash-lite-latest"),
        "groq": provider("groq", "https://api.groq.com/openai/v1",
                         "GROQ_API_KEY", "GROQ_MODEL", "openai/gpt-oss-120b"),
        "cerebras": provider("cerebras", "https://api.cerebras.ai/v1",
                             "CEREBRAS_API_KEY", "CEREBRAS_MODEL", "gpt-oss-120b,qwen-3.8-27b"),
        "openrouter": provider("openrouter", "https://openrouter.ai/api/v1",
                               "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "openrouter/free"),
        "ollama": provider("ollama", _env("OLLAMA_URL", "http://localhost:11434/v1"),
                           None, "OLLAMA_MODEL", "qwen3:4b"),
        # Claude Code on this computer, signed in by the owner. There is no key: 9S never sees the sign-in.
        "claude": ProviderSettings("claude", "claude-code", "", _env("CLAUDE_MODEL", "sonnet"),
                                   _env("CLAUDE_CODE", "0").lower() in ("1", "true", "yes")),
    }
    mode = _env("DEFAULT_MODE", "smart").lower()
    return Settings(
        providers=providers,
        smart_order=_list("SMART_ORDER", "gemini,openrouter,groq,cerebras,ollama"),
        fast_order=_list("FAST_ORDER", "groq,cerebras,gemini,openrouter,ollama"),
        default_mode=mode if mode in ("smart", "fast") else "smart",
        owner_name=_env("OWNER_NAME"),
        timezone=_env("TIMEZONE", "UTC") or "UTC",
        web_token=_env("WEB_TOKEN"),
        host=_env("HOST", "127.0.0.1"),
        port=int(_env("PORT", "8909") or 8909),
        telegram_token=_env("TELEGRAM_BOT_TOKEN"),
        telegram_owner_id=_env("TELEGRAM_OWNER_ID"),
        data_dir=Path(_env("DATA_DIR") or ROOT / "data"),
        # The project's own "documents" folder, plus any folders you list in DOCS_DIRS.
        docs_dirs=[ROOT / "documents",
                   *(Path(d.strip().strip('"')) for d in _env("DOCS_DIRS").split(";") if d.strip())],
        calendar_urls=_env("GOOGLE_CALENDAR_ICS").replace(";", " ").split(),
        claude_daily=int(_env("CLAUDE_DAILY", "50") or 50),
        tavily_key=_env("TAVILY_API_KEY"),
        gmail_address=_env("GMAIL_ADDRESS"),
        gmail_password=_env("GMAIL_APP_PASSWORD"),
        briefing_time=_env("BRIEFING_TIME", "08:00"),
        computer_control=sys.platform == "win32" and _env("COMPUTER_CONTROL", "1").lower() in ("1", "true", "yes"),
        all_drives=_env("ALL_DRIVES", "1").lower() in ("1", "true", "yes"),
        learn_from_chats=_env("LEARN_FROM_CHATS", "1").lower() in ("1", "true", "yes"),
        backup_folder=Path.home() / "9S backup" if _env("BACKUP", "1").lower() in ("1", "true", "yes") else None,
        backup_second=Path(second) if (second := _env("BACKUP_DIR")) else None,
        docs_semantic=_env("DOCS_SEMANTIC", "1").lower() in ("1", "true", "yes"),
    )
