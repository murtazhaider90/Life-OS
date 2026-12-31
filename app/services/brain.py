"""Which language model is used, where it runs, and what it is allowed to see.

The choice lives in the database and the key in the operating system's credential store.
Values in .env still work and are used when nothing has been chosen in the app.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..os_models import AppSetting
from . import vault

PRESETS = {
    "ollama": {"name": "On this laptop (Ollama)", "base_url": "http://127.0.0.1:11434/v1", "key_url": None},
    "gemini": {"name": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key_url": "https://aistudio.google.com/apikey"},
    "groq": {"name": "Groq", "base_url": "https://api.groq.com/openai/v1", "key_url": "https://console.groq.com/keys"},
    "openrouter": {"name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "key_url": "https://openrouter.ai/keys"},
    "openai": {"name": "OpenAI", "base_url": "https://api.openai.com/v1", "key_url": "https://platform.openai.com/api-keys"},
    "anthropic": {"name": "Anthropic", "base_url": "https://api.anthropic.com/v1", "key_url": "https://console.anthropic.com/settings/keys"},
    "custom": {"name": "Another compatible service", "base_url": "", "key_url": None},
}
# Kept back from an online service unless switched on. A model on this computer may see all of it.
SHAREABLE = {"mail": "Emails that need something", "study": "Quiz results and weak topics", "wellbeing": "Sleep, focus and phone use"}
SENT = ("Your message and recent conversation, open task titles, the next 7 days of event titles, matching memory, anything you attach or show it, "
        "deadlines and schedule it looks up, and the course passages used to answer")
FIELDS = ("ai_base_url", "ai_model", "ai_fast_model", "ai_api_key")


def is_local(url: str | None) -> bool:
    return (urlsplit(url or "").hostname or "") in {"127.0.0.1", "localhost", "::1"}


def saved(db: Session) -> dict | None:
    row = db.get(AppSetting, "brain")
    return json.loads(row.value_json) if row else None


def apply(db: Session) -> None:
    """Every caller reads the provider from settings, so changing it there changes it everywhere."""
    s, chosen = get_settings(), saved(db)
    if chosen is None:
        env = Settings()
        values = {f: getattr(env, f) for f in FIELDS}
    elif chosen.get("provider") == "off":
        values = dict.fromkeys(FIELDS)
    else:
        values = {"ai_base_url": chosen["base_url"], "ai_model": chosen["model"], "ai_fast_model": None, "ai_api_key": vault.get("ai_key")}
    for k, v in values.items():
        setattr(s, k, v)


def allowed(db: Session) -> set[str]:
    if is_local(get_settings().ai_base_url):
        return set(SHAREABLE)
    return set((saved(db) or {}).get("share", [])) & set(SHAREABLE)


def describe(db: Session) -> dict:
    s, chosen = get_settings(), saved(db) or {}
    on = bool(s.ai_base_url and s.ai_model)
    held = [v for k, v in SHAREABLE.items() if k not in allowed(db)]
    return {"configured": on, "provider": chosen.get("provider") or ("custom" if on else "off"), "model": s.ai_model if on else None, "base_url": s.ai_base_url if on else None,
            "leaves_this_computer": on and not is_local(s.ai_base_url), "share": sorted(allowed(db)), "shareable": SHAREABLE, "has_key": bool(s.ai_api_key),
            "what_is_sent": SENT + "." + (f" Held back: {'; '.join(held).lower()}. Meals, training and grades are never sent." if held else " Meals, training and grades are never sent."),
            "presets": PRESETS}


def _check_url(url: str) -> str:
    url = url.strip().rstrip("/")
    u = urlsplit(url)
    if u.username or u.password or not u.hostname or (u.scheme != "https" and not (u.scheme == "http" and is_local(url))):
        raise ValueError("the address must start with https://, unless the model runs on this computer")
    return url


def _headers(url: str, key: str | None) -> dict:
    h = {"Authorization": f"Bearer {key}"} if key else {}
    if urlsplit(url).hostname == "api.anthropic.com" and key:
        h |= {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return h


def models(provider: str, base_url: str | None, key: str | None, transport=None) -> list[str]:
    """Ask the service what it offers, which also proves that the address and key work."""
    if provider not in PRESETS:
        raise ValueError("unknown provider")
    url = _check_url(base_url if provider == "custom" and base_url else PRESETS[provider]["base_url"])
    if not key and url == (get_settings().ai_base_url or "").rstrip("/"):
        key = get_settings().ai_api_key
    try:
        with httpx.Client(timeout=12, transport=transport) as c:
            r = c.get(f"{url}/models", headers=_headers(url, key))
    except httpx.HTTPError as exc:
        raise ValueError("Ollama is not running on this laptop; install it from ollama.com and open it" if provider == "ollama" else f"could not reach that service ({type(exc).__name__})") from exc
    if r.status_code in (400, 401, 403):
        raise ValueError("that key was not accepted")
    if r.status_code >= 400:
        raise ValueError(f"the service answered with an error ({r.status_code})")
    try:
        found = [str(m["id"]).removeprefix("models/") for m in r.json()["data"]]
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("that address does not look like a compatible model service") from exc
    skip = ("embed", "whisper", "tts", "image", "audio", "moderation", "dall-e", "sora", "veo", "imagen", "realtime", "guard", "aqa", "lyria", "transcribe")
    return sorted(m for m in found if not any(x in m.lower() for x in skip))


def choose(db: Session, provider: str, model: str | None = None, base_url: str | None = None, key: str | None = None, share: list[str] | None = None, accepted: bool = False) -> dict:
    row = db.get(AppSetting, "brain") or AppSetting(key="brain", value_json="{}")
    if provider == "off":
        vault.forget("ai_key")
        value = {"provider": "off"}
    else:
        if provider not in PRESETS or not (model or "").strip():
            raise ValueError("choose a provider and a model")
        url = _check_url(base_url if provider == "custom" and base_url else PRESETS[provider]["base_url"])
        if not is_local(url) and not accepted:
            raise ValueError("confirm what will be sent to this service first")
        old = saved(db) or {}
        if key:
            vault.put("ai_key", key.strip())
        elif old.get("base_url") != url:
            vault.forget("ai_key")  # never hand one service's key to another
        value = {"provider": provider, "base_url": url, "model": model.strip()[:160], "share": sorted(set(share or []) & set(SHAREABLE))}
    row.value_json = json.dumps(value)
    db.add(row)
    db.commit()
    apply(db)
    return describe(db)
