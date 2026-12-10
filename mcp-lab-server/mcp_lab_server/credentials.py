from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import re

from dotenv import load_dotenv


def _norm(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).upper().strip("_")


@dataclass
class Credentials:
    username: str
    password: str
    enable_password: str | None = None
    api_key: str | None = None
    transport: str | None = None  # e.g. ssh/eapi/auto for arista


_LOADED = False


def load_env(env_file: str | os.PathLike[str] | None = None) -> None:
    """Load .env once.

    Resolution order:
    - explicit env_file arg
    - MCP_LAB_ENV_FILE env var
    - mcp-lab-server/.env next to this package
    - current working directory .env (dotenv default behavior as fallback)
    """
    global _LOADED
    if _LOADED:
        return

    candidates: list[Path] = []
    if env_file:
        candidates.append(Path(env_file))
    if os.environ.get("MCP_LAB_ENV_FILE"):
        candidates.append(Path(os.environ["MCP_LAB_ENV_FILE"]))
    # package-local .env (mcp-lab-server/.env)
    candidates.append(Path(__file__).resolve().parents[1] / ".env")

    for path in candidates:
        if path.exists():
            load_dotenv(path, override=False)
            _LOADED = True
            return

    # fallback: load .env from CWD if present
    load_dotenv(override=False)
    _LOADED = True


def _platform_prefix(platform: str) -> str:
    if platform == "arista_eos":
        return "ARISTA"
    if platform == "cisco_ios":
        return "CISCO"
    if platform == "paloalto_panos":
        return "PALOALTO"
    return _norm(platform)


def get_credentials(device_name: str, platform: str, env_file: str | os.PathLike[str] | None = None) -> Credentials:
    load_env(env_file)

    dev = _norm(device_name)
    prefix = _platform_prefix(platform)

    def pick(*keys: str) -> str | None:
        for k in keys:
            v = os.environ.get(k)
            if v is not None and v != "":
                return v
        return None

    username = pick(f"{dev}_USERNAME", f"{prefix}_USERNAME", "LAB_USERNAME")
    password = pick(f"{dev}_PASSWORD", f"{prefix}_PASSWORD", "LAB_PASSWORD")
    enable_password = pick(f"{dev}_ENABLE_PASSWORD", f"{prefix}_ENABLE_PASSWORD", "LAB_ENABLE_PASSWORD")
    api_key = pick(f"{dev}_API_KEY", f"{prefix}_API_KEY")
    transport = pick(f"{dev}_TRANSPORT", f"{prefix}_TRANSPORT")

    if not username or not password:
        raise ValueError(
            f"Missing credentials for {device_name} ({platform}). "
            f"Set {dev}_USERNAME/{dev}_PASSWORD or {prefix}_USERNAME/{prefix}_PASSWORD in .env."
        )

    return Credentials(
        username=username,
        password=password,
        enable_password=enable_password,
        api_key=api_key,
        transport=transport.lower() if transport else None,
    )


def get_setting(name: str, default: str | None = None) -> str | None:
    load_env()
    val = os.environ.get(name)
    return val if val not in (None, "") else default


def get_bool_setting(name: str, default: bool = False) -> bool:
    val = get_setting(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "y", "on"}
