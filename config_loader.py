"""
Config loader — reads config.yaml and substitutes ${ENV_VAR} placeholders.
"""
import os
import re
import yaml
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

_CONFIG_PATH = Path(__file__).parent / "config.yaml"
_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _interpolate(obj):
    if isinstance(obj, str):
        return _ENV_PATTERN.sub(lambda m: os.getenv(m.group(1), ""), obj)
    if isinstance(obj, dict):
        return {k: _interpolate(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_interpolate(v) for v in obj]
    return obj


def load_config(path=_CONFIG_PATH):
    with open(path, "r") as f:
        raw = yaml.safe_load(f)
    return _interpolate(raw)


cfg = load_config()


def get_config():
    return cfg


def get_anthropic_key():
    key = cfg["anthropic"]["api_key"]
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY missing — check .env")
    return key


def get_serpapi_key():
    key = cfg["serpapi"]["api_key"]
    if not key:
        raise RuntimeError("SERPAPI_API_KEY missing — check .env")
    return key


def get_perplexity_key():
    return cfg.get("perplexity", {}).get("api_key", "")


def get_model(role="bulk"):
    return cfg["anthropic"]["models"][role]


def get_path(name):
    return cfg["paths"][name]


def current_year():
    return cfg["defaults"]["current_year"]


# ─── Tenant-aware accessors ───────────────────────────────────────────────

def list_tenants() -> list:
    """Return all configured tenant IDs."""
    return list(cfg.get("tenants", {}).keys())


def get_tenant_config(tenant_id: str) -> dict:
    """Return the full config block for a tenant. Raises KeyError if unknown."""
    tenants = cfg.get("tenants", {})
    if tenant_id not in tenants:
        raise KeyError(f"Unknown tenant: {tenant_id!r}")
    return tenants[tenant_id]


def get_tenant_display_name(tenant_id: str) -> str:
    try:
        return get_tenant_config(tenant_id)["display_name"]
    except (KeyError, TypeError):
        return tenant_id


def get_anthropic_key(tenant_id: str = None) -> str:
    if tenant_id:
        try:
            key = get_tenant_config(tenant_id).get("anthropic_api_key", "")
            if key:
                return key
        except KeyError:
            pass
    key = cfg["anthropic"]["api_key"]
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY missing — check .env")
    return key


def get_serpapi_key(tenant_id: str = None) -> str:
    if tenant_id:
        try:
            key = get_tenant_config(tenant_id).get("serpapi_api_key", "")
            if key:
                return key
        except KeyError:
            pass
    key = cfg["serpapi"]["api_key"]
    if not key:
        raise RuntimeError("SERPAPI_API_KEY missing — check .env")
    return key


def get_base_url(tenant_id: str) -> str:
    try:
        return get_tenant_config(tenant_id)["base_url"]
    except (KeyError, TypeError):
        return cfg.get("link_engine", {}).get("base_url", "")


def get_link_engine_db_path(tenant_id: str) -> str:
    try:
        return get_tenant_config(tenant_id)["link_engine_db"]
    except (KeyError, TypeError):
        return cfg.get("paths", {}).get("link_engine_db", "data/link_engine.db")


def get_brand_voice_path(tenant_id: str) -> str:
    try:
        return get_tenant_config(tenant_id)["brand_voice_file"]
    except (KeyError, TypeError):
        return "prompts/brand_voice_alldoors.md"


def get_content_domain(tenant_id: str) -> str:
    try:
        return get_tenant_config(tenant_id).get("content_domain", "real_estate")
    except (KeyError, TypeError):
        return "real_estate"


def get_competitors(tenant_id: str) -> list:
    try:
        return list(get_tenant_config(tenant_id).get("competitors", []))
    except (KeyError, TypeError):
        return list(cfg.get("competitors", []))


def is_feature_enabled(name: str) -> bool:
    """Return True if the named feature flag is set to true in config.yaml."""
    return bool(cfg.get("features", {}).get(name, False))