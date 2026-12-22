"""Local profiles for user-selected OpenAI-compatible inference services."""
import re
from urllib.parse import urlsplit

BUILTINS = ("ollama", "nvidia", "openai", "anthropic", "gemini")
_RESERVED = {*BUILTINS, "nim", "local", "main", "advisor", "orchestrator", "synthesizer",
             "orch", "synth", "set-key", "setkey"}


def validate_url(value):
    """Require a base URL, never inline credentials, query parameters or fragments."""
    if not isinstance(value, str) or not re.fullmatch(r"https?://[a-zA-Z0-9._:/~\[\]-]+", value):
        raise ValueError("Use a provider base URL without credentials, query or fragment.")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError("Invalid provider URL.") from None
    if not host or port == 0 or (parts.scheme != "https" and host not in {"localhost", "127.0.0.1", "::1"}):
        raise ValueError("Use HTTPS for remote providers. HTTP is allowed only on loopback.")
    base = value.rstrip("/")
    if base.endswith("/chat/completions"):
        raise ValueError("Enter only the base URL, without /chat/completions.")
    return base


def valid_name(name):
    return isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name) and name not in _RESERVED


def valid_model(model):
    return isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}", model)


def keyring_account(cfg, name):
    """Keep credentials separate even when another workspace uses the same alias."""
    profile = profiles(cfg).get(name)
    return f"{name}@{profile['base_url']}" if profile else name


def profiles(cfg):
    saved = cfg.get("custom_providers", {})
    result = {}
    if not isinstance(saved, dict):
        return result
    for name, item in saved.items():
        if not valid_name(name) or not isinstance(item, dict):
            continue
        models = item.get("models")
        if not isinstance(models, list) or not models or not all(map(valid_model, models)):
            continue
        try:
            base = validate_url(item.get("base_url"))
        except ValueError:
            continue
        result[name] = {"base_url": base, "models": list(dict.fromkeys(models))}
    return result
