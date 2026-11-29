"""Multi-backend support for AI generation (Claude, Gemini, Copilot)."""

import functools
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable


class AIBackend(Enum):
    """Supported generation backends."""

    CLAUDE = "claude"
    CURSOR = "cursor"
    GEMINI = "gemini"
    COPILOT = "copilot"


@dataclass(frozen=True)
class ModelInfo:
    """A model available in a backend."""

    id: str
    alias: str
    display_name: str
    is_default: bool = False
    tier: int = 2  # 1=powerful/expensive, 2=balanced, 3=cheap/fast


@dataclass(frozen=True)
class BackendInfo:
    """Static metadata for a backend."""

    id: AIBackend
    name: str
    cli_command: str
    supports_stream_json: bool
    models: tuple[ModelInfo, ...]
    default_model: str  # alias of the default model
    usage_command: tuple[str, ...] | None
    usage_url: str | None
    version_command: tuple[str, ...]
    icon: str  # material icon name
    slash_commands: dict[str, str] = field(default_factory=dict)
    mode_flags: dict[str, list[str]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Backend registry
# ---------------------------------------------------------------------------

BACKENDS: dict[AIBackend, BackendInfo] = {
    AIBackend.CLAUDE: BackendInfo(
        id=AIBackend.CLAUDE,
        name="Claude Code",
        cli_command="claude",
        supports_stream_json=True,
        models=(
            ModelInfo("claude-fable-5-2", "fable", "Claude Fable 5.2", tier=1),
            ModelInfo(
                "claude-opus-5-5", "opus", "Claude Opus 5.5", is_default=True, tier=1
            ),
            ModelInfo("claude-opus-5", "opus-5", "Claude Opus 5", tier=1),
            ModelInfo("claude-opus-4-8", "opus-4.8", "Claude Opus 4.8", tier=1),
            ModelInfo("claude-opus-4-7", "opus-4.7", "Claude Opus 4.7", tier=1),
            ModelInfo("claude-opus-4-6", "opus-4.6", "Claude Opus 4.6", tier=1),
            ModelInfo("claude-sonnet-5-5", "sonnet", "Claude Sonnet 5.5", tier=2),
            ModelInfo("claude-sonnet-5", "sonnet-5", "Claude Sonnet 5", tier=2),
            ModelInfo("claude-sonnet-4-6", "sonnet-4.6", "Claude Sonnet 4.6", tier=2),
            ModelInfo("claude-haiku-5-5", "haiku", "Claude Haiku 5.5", tier=3),
            ModelInfo("claude-haiku-4-5", "haiku-4.5", "Claude Haiku 4.5", tier=3),
            ModelInfo("claude-fable-5-1", "fable-5.1", "Claude Fable 5.1", tier=1),
            ModelInfo("claude-fable-5", "fable-5", "Claude Fable 5", tier=1),
            ModelInfo("claude-opus-4-5", "opus-4.5", "Claude Opus 4.5", tier=1),
        ),
        default_model="opus",
        usage_command=None,
        usage_url="https://console.anthropic.com/settings/billing",
        version_command=("claude", "--version"),
        icon="smart_toy",
        slash_commands={
            "skills": "List all project skills found in .claude/skills/ directory. Show each skill name and description."
        },
        mode_flags={},
    ),
    AIBackend.CURSOR: BackendInfo(
        id=AIBackend.CURSOR,
        name="Cursor Agent",
        cli_command="agent",
        supports_stream_json=True,
        models=(
            # Tier 2 — balanced (default)
            ModelInfo("auto", "auto", "Auto (recommended)", is_default=True, tier=2),
            ModelInfo("composer-2.5", "composer-2.5", "Composer 2.5", tier=2),
            ModelInfo(
                "claude-sonnet-5-5-high",
                "claude-sonnet-5-5-high",
                "Claude Sonnet 5.5",
                tier=2,
            ),
            ModelInfo("grok-4.7-high", "grok-4.7-high", "Grok 4.7", tier=2),
            ModelInfo(
                "claude-sonnet-5-high",
                "claude-sonnet-5-high",
                "Claude Sonnet 5",
                tier=2,
            ),
            ModelInfo(
                "claude-sonnet-5-thinking-high",
                "claude-sonnet-5-thinking-high",
                "Claude Sonnet 5 (thinking)",
                tier=2,
            ),
            ModelInfo(
                "gpt-5.6-terra-medium", "gpt-5.6-terra-medium", "GPT-5.6 Terra", tier=2
            ),
            ModelInfo("kimi-k3-max", "kimi-k3-max", "Kimi K3", tier=2),
            ModelInfo(
                "gemini-4-hydrogen-high",
                "gemini-4-hydrogen-high",
                "Gemini 4 Hydrogen",
                tier=2,
            ),
            ModelInfo(
                "claude-4.6-sonnet-medium",
                "claude-4.6-sonnet-medium",
                "Claude 4.6 Sonnet",
                tier=2,
            ),
            ModelInfo(
                "claude-4.6-sonnet-medium-thinking",
                "claude-4.6-sonnet-medium-thinking",
                "Claude 4.6 Sonnet (thinking)",
                tier=2,
            ),
            ModelInfo("gpt-5.4-medium", "gpt-5.4-medium", "GPT-5.4 Medium", tier=2),
            ModelInfo("gpt-5.3-codex", "gpt-5.3-codex", "GPT-5.3 Codex", tier=2),
            ModelInfo(
                "claude-4.5-sonnet", "claude-4.5-sonnet", "Claude 4.5 Sonnet", tier=2
            ),
            # Tier 1 — powerful
            ModelInfo(
                "claude-fable-5-2-high",
                "claude-fable-5-2-high",
                "Claude Fable 5.2 (no ZDR)",
                tier=1,
            ),
            ModelInfo(
                "claude-fable-5-1-high",
                "claude-fable-5-1-high",
                "Claude Fable 5.1 (no ZDR)",
                tier=1,
            ),
            ModelInfo(
                "claude-opus-5-5-medium",
                "claude-opus-5-5-medium",
                "Claude Opus 5.5",
                tier=1,
            ),
            ModelInfo(
                "claude-opus-5-5-max",
                "claude-opus-5-5-max",
                "Claude Opus 5.5 Max",
                tier=1,
            ),
            ModelInfo(
                "claude-opus-5-high", "claude-opus-5-high", "Claude Opus 5", tier=1
            ),
            ModelInfo(
                "gpt-5.6-sol-medium", "gpt-5.6-sol-medium", "GPT-5.6 Sol", tier=1
            ),
            ModelInfo(
                "gpt-5.6-sol-high", "gpt-5.6-sol-high", "GPT-5.6 Sol High", tier=1
            ),
            ModelInfo(
                "claude-opus-4-7-max",
                "claude-opus-4-7-max",
                "Claude Opus 4.7 Max",
                tier=1,
            ),
            ModelInfo(
                "claude-opus-4-7-thinking-max",
                "claude-opus-4-7-thinking-max",
                "Claude Opus 4.7 Max (thinking)",
                tier=1,
            ),
            ModelInfo(
                "claude-4.6-opus-max",
                "claude-4.6-opus-max",
                "Claude 4.6 Opus Max",
                tier=1,
            ),
            ModelInfo(
                "claude-4.6-opus-max-thinking",
                "claude-4.6-opus-max-thinking",
                "Claude 4.6 Opus Max (thinking)",
                tier=1,
            ),
            ModelInfo("gpt-5.5-high", "gpt-5.5-high", "GPT-5.5 High", tier=1),
            ModelInfo(
                "gpt-5.5-extra-high", "gpt-5.5-extra-high", "GPT-5.5 Extra High", tier=1
            ),
            ModelInfo("gpt-5.4-xhigh", "gpt-5.4-xhigh", "GPT-5.4 XHigh", tier=1),
            ModelInfo(
                "gemini-4-carbon-high",
                "gemini-4-carbon-high",
                "Gemini 4 Carbon",
                tier=1,
            ),
            ModelInfo(
                "gemini-4-neon-high", "gemini-4-neon-high", "Gemini 4 Neon", tier=1
            ),
            ModelInfo(
                "gemini-4-argon-high", "gemini-4-argon-high", "Gemini 4 Argon", tier=1
            ),
            ModelInfo("gemini-3.1-pro", "gemini-3.1-pro", "Gemini 3.1 Pro", tier=1),
            # Tier 3 — fast / cheap
            ModelInfo(
                "composer-2.5-fast", "composer-2.5-fast", "Composer 2.5 Fast", tier=3
            ),
            ModelInfo(
                "claude-haiku-5-5-thinking-medium",
                "claude-haiku-5-5-thinking-medium",
                "Claude Haiku 5.5",
                tier=3,
            ),
            ModelInfo(
                "gpt-5.6-luna-medium", "gpt-5.6-luna-medium", "GPT-5.6 Luna", tier=3
            ),
            ModelInfo(
                "gemini-3.8-flash-medium",
                "gemini-3.8-flash-medium",
                "Gemini 3.8 Flash",
                tier=3,
            ),
            ModelInfo(
                "gpt-5.4-mini-medium", "gpt-5.4-mini-medium", "GPT-5.4 Mini", tier=3
            ),
            ModelInfo("gpt-5-mini", "gpt-5-mini", "GPT-5 Mini", tier=3),
            ModelInfo(
                "gpt-5.4-nano-medium", "gpt-5.4-nano-medium", "GPT-5.4 Nano", tier=3
            ),
            ModelInfo("gemini-3-flash", "gemini-3-flash", "Gemini 3 Flash", tier=3),
        ),
        default_model="auto",
        usage_command=None,
        usage_url="https://www.cursor.com/settings",
        version_command=("agent", "--version"),
        icon="code",
        slash_commands={"usage": "/usage", "skills": "/skill"},
        mode_flags={"ask": ["--mode", "ask"], "plan": ["--mode", "plan"]},
    ),
    AIBackend.GEMINI: BackendInfo(
        id=AIBackend.GEMINI,
        name="Gemini CLI",
        cli_command="gemini",
        supports_stream_json=True,
        models=(
            # IDs per Google's Gemini API model docs (2026-11-29). The gemini CLI
            # rejects free-tier individual accounts (IneligibleTierError), so they
            # could not be exercised with `gemini -m` on the build machine.
            # Deprecated IDs that Google silently reroutes to another model
            # (3.7/3.5 Flash, 2.5 Pro/Flash) are dropped: picking them would not
            # run the model the picker names.
            ModelInfo("auto", "auto", "Auto (recommended)", is_default=True, tier=2),
            ModelInfo("gemini-4-carbon", "carbon", "Gemini 4 Carbon", tier=1),
            ModelInfo("gemini-4-neon", "neon", "Gemini 4 Neon", tier=1),
            ModelInfo("gemini-4-argon", "argon", "Gemini 4 Argon", tier=1),
            ModelInfo(
                "gemini-3.1-pro-preview", "pro", "Gemini 3.1 Pro Preview", tier=1
            ),
            ModelInfo("gemini-4-hydrogen", "hydrogen", "Gemini 4 Hydrogen", tier=2),
            ModelInfo("gemini-3.8-flash", "flash", "Gemini 3.8 Flash", tier=2),
            ModelInfo("gemini-3.6-flash", "3.6-flash", "Gemini 3.6 Flash", tier=2),
            ModelInfo(
                "gemini-3-flash-preview", "3-flash", "Gemini 3 Flash Preview", tier=2
            ),
            ModelInfo(
                "gemini-3.5-flash-lite", "flash-lite", "Gemini 3.5 Flash-Lite", tier=3
            ),
            ModelInfo(
                "gemini-3.1-flash-lite",
                "3.1-flash-lite",
                "Gemini 3.1 Flash-Lite",
                tier=3,
            ),
            # 2.5 Flash-Lite is "Limited Access" (existing users) upstream — kept
            # for pinned configs; 2.5 Pro and 2.5 Flash shut down on 2026-12-01.
            ModelInfo(
                "gemini-2.5-flash-lite",
                "2.5-flash-lite",
                "Gemini 2.5 Flash-Lite",
                tier=3,
            ),
        ),
        default_model="auto",
        usage_command=None,
        usage_url="https://ai.google.dev",
        version_command=("gemini", "--version"),
        icon="diamond",
        slash_commands={
            "usage": "/stats",
            "skills": "List all project skills or extensions found in this directory. Show each name and description.",
        },
        mode_flags={},
    ),
    AIBackend.COPILOT: BackendInfo(
        id=AIBackend.COPILOT,
        name="GitHub Copilot",
        cli_command="copilot",
        supports_stream_json=False,
        models=(
            # IDs match the `model` values listed by `copilot help config`
            # (Copilot CLI 1.0.117, 2026-11-29) — dotted versions, not dashes.
            # `auto` is not in that list but is the stored ID of Auto mode
            # (shown as "Copilot Fusion"). Variant IDs such as
            # `claude-opus-4.8-fast` are left out.
            # Tier 2 — balanced (default)
            ModelInfo(
                "claude-sonnet-5.5",
                "claude-sonnet-5.5",
                "Claude Sonnet 5.5",
                is_default=True,
                tier=2,
            ),
            ModelInfo("auto", "auto", "Auto (Copilot Fusion)", tier=2),
            ModelInfo("claude-sonnet-5", "claude-sonnet-5", "Claude Sonnet 5", tier=2),
            ModelInfo(
                "claude-sonnet-4.6", "claude-sonnet-4.6", "Claude Sonnet 4.6", tier=2
            ),
            ModelInfo("gpt-6.1-terra", "gpt-6.1-terra", "GPT-6.1 Terra", tier=2),
            ModelInfo("mai-code-2", "mai-code-2", "MAI-Code 2", tier=2),
            ModelInfo(
                "gemini-4-hydrogen", "gemini-4-hydrogen", "Gemini 4 Hydrogen", tier=2
            ),
            ModelInfo("gpt-5.3-codex", "gpt-5.3-codex", "GPT-5.3 Codex", tier=2),
            ModelInfo(
                "gemini-3.8-flash", "gemini-3.8-flash", "Gemini 3.8 Flash", tier=2
            ),
            ModelInfo("kimi-k3", "kimi-k3", "Kimi K3", tier=2),
            ModelInfo("grok-4.7", "grok-4.7", "Grok 4.7", tier=2),
            # Tier 1 — powerful
            ModelInfo(
                "claude-fable-5.2", "claude-fable-5.2", "Claude Fable 5.2", tier=1
            ),
            ModelInfo(
                "claude-fable-5.1", "claude-fable-5.1", "Claude Fable 5.1", tier=1
            ),
            ModelInfo("claude-opus-5.5", "claude-opus-5.5", "Claude Opus 5.5", tier=1),
            ModelInfo("claude-fable-5", "claude-fable-5", "Claude Fable 5", tier=1),
            ModelInfo("claude-opus-4.8", "claude-opus-4.8", "Claude Opus 4.8", tier=1),
            ModelInfo("gpt-6.2-sol", "gpt-6.2-sol", "GPT-6.2 Sol", tier=1),
            ModelInfo("gpt-6.2-astra", "gpt-6.2-astra", "GPT-6.2 Astra", tier=1),
            ModelInfo("gpt-6.1-sol", "gpt-6.1-sol", "GPT-6.1 Sol", tier=1),
            ModelInfo("gpt-6-sol", "gpt-6-sol", "GPT-6 Sol", tier=1),
            ModelInfo("gpt-6-astra", "gpt-6-astra", "GPT-6 Astra", tier=1),
            ModelInfo("gemini-4-carbon", "gemini-4-carbon", "Gemini 4 Carbon", tier=1),
            ModelInfo("gemini-4-neon", "gemini-4-neon", "Gemini 4 Neon", tier=1),
            ModelInfo("gemini-4-argon", "gemini-4-argon", "Gemini 4 Argon", tier=1),
            ModelInfo("gpt-5.6-sol", "gpt-5.6-sol", "GPT-5.6 Sol", tier=1),
            # Tier 3 — fast / cheap
            ModelInfo(
                "claude-haiku-5.5", "claude-haiku-5.5", "Claude Haiku 5.5", tier=3
            ),
            ModelInfo(
                "claude-haiku-4.5", "claude-haiku-4.5", "Claude Haiku 4.5", tier=3
            ),
            ModelInfo("gpt-6-luna", "gpt-6-luna", "GPT-6 Luna", tier=3),
            ModelInfo("gpt-5.6-luna", "gpt-5.6-luna", "GPT-5.6 Luna", tier=3),
            ModelInfo(
                "mai-code-2-flash", "mai-code-2-flash", "MAI-Code 2 Flash", tier=3
            ),
            ModelInfo(
                "mai-code-1.1-flash",
                "mai-code-1.1-flash",
                "MAI-Code 1.1 Flash",
                tier=3,
            ),
        ),
        default_model="claude-sonnet-5.5",
        usage_command=None,
        usage_url="https://github.com/settings/billing",
        version_command=("copilot", "--version"),
        icon="hub",
        slash_commands={"usage": "/usage", "skills": "/skill list"},
        mode_flags={},
    ),
}

# ---------------------------------------------------------------------------
# Configuration persistence (~/.skillnir/config.json)
# ---------------------------------------------------------------------------

CONFIG_DIR = Path.home() / ".skillnir"
CONFIG_FILE = CONFIG_DIR / "config.json"


def _find_data_dir() -> Path | None:
    """Walk up from this file to find .data/ directory."""
    current = Path(__file__).resolve().parent
    for _ in range(5):
        candidate = current / ".data"
        if candidate.is_dir():
            return candidate
        current = current.parent
    cwd_candidate = Path.cwd() / ".data"
    return cwd_candidate if cwd_candidate.is_dir() else None


def _find_pyproject() -> Path | None:
    """Walk up from this file to find the project's pyproject.toml."""
    current = Path(__file__).resolve().parent
    for _ in range(6):
        candidate = current / "pyproject.toml"
        if candidate.is_file():
            return candidate
        current = current.parent
    cwd_candidate = Path.cwd() / "pyproject.toml"
    return cwd_candidate if cwd_candidate.is_file() else None


@functools.lru_cache(maxsize=1)
def get_app_version() -> str:
    """Return Skillnir's version string from pyproject.toml.

    Reads ``[project].version`` directly so the UI/CLI always reflect the
    source of truth. Falls back to installed package metadata, then to an
    empty string when neither is available (so callers can omit the badge).
    """
    pyproject = _find_pyproject()
    if pyproject is not None:
        try:
            import tomllib

            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            version = data.get("project", {}).get("version", "")
            if version:
                return str(version)
        except OSError, ValueError, KeyError:
            pass
    try:
        from importlib.metadata import PackageNotFoundError, version

        return version("skillnir")
    except PackageNotFoundError, ValueError:
        return ""


def _discover_prompt_versions() -> tuple[str, ...]:
    """Scan .data/promptsv* directories and return sorted version tuple."""
    data_dir = _find_data_dir()
    if not data_dir or not data_dir.is_dir():
        return ("v1",)
    versions: list[str] = []
    for d in sorted(data_dir.iterdir()):
        if d.is_dir() and d.name.startswith("promptsv"):
            num = d.name.removeprefix("promptsv")
            versions.append(f"v{num}")
    return tuple(versions) if versions else ("v1",)


@functools.lru_cache(maxsize=1)
def get_prompt_versions() -> tuple[str, ...]:
    """Return discovered prompt versions (cached after first call)."""
    return _discover_prompt_versions()


def get_prompt_version_labels() -> dict[str, str]:
    """Generate labels from discovered versions."""
    return {v: v for v in get_prompt_versions()}


def _default_prompt_version() -> str:
    """Return the latest discovered prompt version."""
    return get_prompt_versions()[-1]


PROMPT_VERSIONS = get_prompt_versions()
PROMPT_VERSION_LABELS = get_prompt_version_labels()


# Per-provider cipher field mapping. Ordered dict so iteration is
# stable in the Settings UI (expansion panel order matches registry).
# Keep this in sync with ``skillnir.notifications.providers.PROVIDERS``.
_CIPHER_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "gchat": ("gchat_webhook_cipher",),
    "slack": ("slack_webhook_cipher",),
    "discord": ("discord_webhook_cipher",),
    "teams": ("teams_webhook_cipher",),
    "telegram": ("telegram_bot_token_cipher", "telegram_chat_id_cipher"),
    "cliq": ("cliq_webhook_cipher",),
}

# Maps each cipher field to its logical credential key name. Used by
# ``get_provider_credentials`` to zip back into ``{"url": ...}`` or
# ``{"bot_token": ..., "chat_id": ...}`` dicts for the Settings UI and
# sender signatures.
_CIPHER_FIELD_TO_KEY: dict[str, str] = {
    "gchat_webhook_cipher": "url",
    "slack_webhook_cipher": "url",
    "discord_webhook_cipher": "url",
    "teams_webhook_cipher": "url",
    "telegram_bot_token_cipher": "bot_token",
    "telegram_chat_id_cipher": "chat_id",
    "cliq_webhook_cipher": "url",
}

_VALID_PROVIDER_IDS: frozenset[str] = frozenset(_CIPHER_FIELD_MAP.keys()) | {""}

# ── Effort + thinking config (Claude SDK only) ──
EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
THINKING_MODES: tuple[str, ...] = ("adaptive", "disabled")
DEFAULT_EFFORT = "high"
DEFAULT_THINKING_MODE = "adaptive"


@dataclass
class AppConfig:
    """User's persisted backend/model + notification preferences.

    Per-provider credentials are stored encrypted at rest as Fernet tokens
    bound to the local machine + per-install UUID. Use
    :meth:`get_provider_credentials` / :meth:`set_provider_credentials`
    instead of touching the cipher fields directly.
    """

    backend: AIBackend = AIBackend.CLAUDE
    model: str = "opus"
    prompt_version: str = field(default_factory=_default_prompt_version)
    compress_prompts: bool = False
    # ── Claude SDK reasoning controls (other backends ignore) ──
    effort: str = DEFAULT_EFFORT  # low | medium | high | xhigh | max
    thinking_mode: str = DEFAULT_THINKING_MODE  # adaptive | disabled
    # ── Notification credentials (one cipher field per secret) ──
    gchat_webhook_cipher: str = ""
    slack_webhook_cipher: str = ""
    discord_webhook_cipher: str = ""
    teams_webhook_cipher: str = ""
    telegram_bot_token_cipher: str = ""
    telegram_chat_id_cipher: str = ""
    cliq_webhook_cipher: str = ""
    notifications_enabled: bool = False
    active_provider: str = ""  # "" | "gchat" | "slack" | ... | "cliq"

    # ── Generic per-provider credential accessors ────────────────────────

    def get_provider_credentials(self, provider: str) -> dict[str, str]:
        """Decrypt and return the named provider's credentials as a dict.

        Returns ``{}`` if the provider id is unknown, or a dict like
        ``{"url": "..."}`` / ``{"bot_token": "...", "chat_id": "..."}``.
        Missing or decrypt-failing fields come back as empty strings.
        """
        from skillnir.crypto import decrypt_string

        cipher_fields = _CIPHER_FIELD_MAP.get(provider)
        if not cipher_fields:
            return {}
        creds: dict[str, str] = {}
        for cipher_field in cipher_fields:
            key = _CIPHER_FIELD_TO_KEY[cipher_field]
            cipher = getattr(self, cipher_field, "") or ""
            creds[key] = decrypt_string(cipher) if cipher else ""
        return creds

    def set_provider_credentials(self, provider: str, creds: dict[str, str]) -> None:
        """Encrypt and store ``creds`` for the named provider.

        Missing keys in ``creds`` are treated as empty strings (which
        clears that field's cipher).
        """
        from skillnir.crypto import encrypt_string

        cipher_fields = _CIPHER_FIELD_MAP.get(provider)
        if not cipher_fields:
            return
        for cipher_field in cipher_fields:
            key = _CIPHER_FIELD_TO_KEY[cipher_field]
            value = (creds.get(key) or "").strip()
            setattr(self, cipher_field, encrypt_string(value) if value else "")

    def clear_provider_credentials(self, provider: str) -> None:
        """Wipe all cipher fields for the named provider."""
        cipher_fields = _CIPHER_FIELD_MAP.get(provider)
        if not cipher_fields:
            return
        for cipher_field in cipher_fields:
            setattr(self, cipher_field, "")

    def has_provider_credentials(self, provider: str) -> bool:
        """True iff all required cipher fields for ``provider`` are non-empty."""
        cipher_fields = _CIPHER_FIELD_MAP.get(provider)
        if not cipher_fields:
            return False
        return all(getattr(self, f, "") for f in cipher_fields)

    # ── Legacy single-URL accessors (back-compat shims) ──────────────────

    def get_webhook_url(self) -> str:
        """Decrypt and return the *Google Chat* webhook URL.

        Deprecated: prefer :meth:`get_provider_credentials`. Kept so
        existing tests and third-party call sites keep working.
        """
        return self.get_provider_credentials("gchat").get("url", "")

    def set_webhook_url(self, url: str) -> None:
        """Encrypt and store the *Google Chat* webhook URL.

        Deprecated: prefer :meth:`set_provider_credentials`.
        """
        self.set_provider_credentials("gchat", {"url": url})

    # ── Serialization ────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "backend": self.backend.value,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "compress_prompts": self.compress_prompts,
            "effort": self.effort,
            "thinking_mode": self.thinking_mode,
            "gchat_webhook_cipher": self.gchat_webhook_cipher,
            "slack_webhook_cipher": self.slack_webhook_cipher,
            "discord_webhook_cipher": self.discord_webhook_cipher,
            "teams_webhook_cipher": self.teams_webhook_cipher,
            "telegram_bot_token_cipher": self.telegram_bot_token_cipher,
            "telegram_chat_id_cipher": self.telegram_chat_id_cipher,
            "cliq_webhook_cipher": self.cliq_webhook_cipher,
            "notifications_enabled": self.notifications_enabled,
            "active_provider": self.active_provider,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AppConfig":
        try:
            backend = AIBackend(d.get("backend", "claude"))
        except ValueError:
            backend = AIBackend.CLAUDE
        model = d.get("model", BACKENDS[backend].default_model)
        valid_aliases = {m.alias for m in BACKENDS[backend].models}
        if model not in valid_aliases:
            model = BACKENDS[backend].default_model
        pv = d.get("prompt_version", _default_prompt_version())
        if pv not in get_prompt_versions():
            pv = _default_prompt_version()
        compress = bool(d.get("compress_prompts", False))
        effort = str(d.get("effort", DEFAULT_EFFORT))
        if effort not in EFFORT_LEVELS:
            effort = DEFAULT_EFFORT
        thinking_mode = str(d.get("thinking_mode", DEFAULT_THINKING_MODE))
        if thinking_mode not in THINKING_MODES:
            thinking_mode = DEFAULT_THINKING_MODE
        gchat_cipher = str(d.get("gchat_webhook_cipher", ""))
        slack_cipher = str(d.get("slack_webhook_cipher", ""))
        discord_cipher = str(d.get("discord_webhook_cipher", ""))
        teams_cipher = str(d.get("teams_webhook_cipher", ""))
        telegram_bot_token_cipher = str(d.get("telegram_bot_token_cipher", ""))
        telegram_chat_id_cipher = str(d.get("telegram_chat_id_cipher", ""))
        cliq_cipher = str(d.get("cliq_webhook_cipher", ""))
        notif_enabled = bool(d.get("notifications_enabled", False))
        active_provider = str(d.get("active_provider", ""))

        # ── One-shot migration from legacy plaintext field ────────────────
        # Previous builds stored the webhook URL in plaintext under
        # ``gchat_webhook_url``. If we see that and no cipher yet, encrypt
        # it on the fly. ``load_config()`` will persist the migration.
        legacy_plaintext = str(d.get("gchat_webhook_url", ""))
        if legacy_plaintext and not gchat_cipher:
            from skillnir.crypto import encrypt_string

            gchat_cipher = encrypt_string(legacy_plaintext)

        # ── Normalize active_provider ─────────────────────────────────────
        if active_provider not in _VALID_PROVIDER_IDS:
            active_provider = ""

        # ── Default active_provider for legacy single-provider configs ────
        # If the user upgrades from the single-provider era (they had gchat
        # configured but `active_provider` didn't exist), auto-set it so
        # their notifications keep working after the upgrade.
        if not active_provider:
            cipher_map = {
                "gchat": gchat_cipher,
                "slack": slack_cipher,
                "discord": discord_cipher,
                "teams": teams_cipher,
                "telegram": telegram_bot_token_cipher and telegram_chat_id_cipher,
                "cliq": cliq_cipher,
            }
            # Prefer gchat (the only pre-existing provider), then the
            # first non-empty in registry order.
            for provider_id in (
                "gchat",
                "slack",
                "discord",
                "teams",
                "telegram",
                "cliq",
            ):
                if cipher_map[provider_id]:
                    active_provider = provider_id
                    break

        return cls(
            backend=backend,
            model=model,
            prompt_version=pv,
            compress_prompts=compress,
            effort=effort,
            thinking_mode=thinking_mode,
            gchat_webhook_cipher=gchat_cipher,
            slack_webhook_cipher=slack_cipher,
            discord_webhook_cipher=discord_cipher,
            teams_webhook_cipher=teams_cipher,
            telegram_bot_token_cipher=telegram_bot_token_cipher,
            telegram_chat_id_cipher=telegram_chat_id_cipher,
            cliq_webhook_cipher=cliq_cipher,
            notifications_enabled=notif_enabled,
            active_provider=active_provider,
        )


def load_config() -> AppConfig:
    """Load config from ~/.skillnir/config.json, or return defaults."""
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            config = AppConfig.from_dict(data)
            # If we just migrated a legacy plaintext webhook URL, persist
            # immediately so the plaintext stops sitting on disk.
            if "gchat_webhook_url" in data:
                try:
                    save_config(config)
                except OSError as exc:
                    # Don't swallow silently: the plaintext webhook URL
                    # is still on disk and the user should know so they
                    # can rotate the webhook in Google Chat.
                    print(
                        "skillnir: WARNING — failed to re-persist config after "
                        f"migrating legacy plaintext webhook URL: {exc}. "
                        "Rotate the webhook in Google Chat and fix "
                        f"{CONFIG_FILE} permissions.",
                        file=sys.stderr,
                    )
            return config
        except json.JSONDecodeError, ValueError, KeyError:
            pass
    # Migrate from old config locations if they exist
    for old_dir_name in (".agenrix", ".ai-injector"):
        old_config = Path.home() / old_dir_name / "config.json"
        if old_config.exists():
            try:
                data = json.loads(old_config.read_text(encoding="utf-8"))
                config = AppConfig.from_dict(data)
                try:
                    save_config(config)
                except OSError:
                    pass
                return config
            except json.JSONDecodeError, ValueError, KeyError:
                pass
    return AppConfig()


def save_config(config: AppConfig) -> None:
    """Persist config to ~/.skillnir/config.json (owner-read/write only)."""
    from skillnir.crypto import write_private_text

    # The file holds the webhook ciphers, which — together with the
    # ``client_id`` and machine fingerprint — are enough to recover the
    # credentials, so it is created 0o600 like crypto.CLIENT_ID_FILE.
    write_private_text(CONFIG_FILE, json.dumps(config.to_dict(), indent=2) + "\n")


# ---------------------------------------------------------------------------
# Detection and info
# ---------------------------------------------------------------------------


def detect_available_backends() -> list[AIBackend]:
    """Return backends whose CLI is found in PATH."""
    available: list[AIBackend] = []
    for backend_id, info in BACKENDS.items():
        if shutil.which(info.cli_command):
            available.append(backend_id)
    # For Claude, also check SDK availability
    if AIBackend.CLAUDE not in available:
        try:
            import claude_agent_sdk  # noqa: F401

            available.insert(0, AIBackend.CLAUDE)
        except ImportError:
            pass
    return available


def get_backend_version(backend: AIBackend) -> str | None:
    """Run --version for the backend CLI and return output."""
    info = BACKENDS[backend]
    try:
        result = subprocess.run(
            list(info.version_command),
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.stdout.strip() if result.returncode == 0 else None
    except FileNotFoundError, subprocess.TimeoutExpired:
        return None


def get_usage_info(backend: AIBackend) -> str | None:
    """Try to fetch usage info from the backend CLI.

    1. Try slash command via ``cli -p "/usage"`` (works for Copilot, Cursor, Gemini).
    2. Fall back to dedicated usage_command if set.
    3. Return None so the UI can fall back to opening usage_url.
    """
    info = BACKENDS[backend]

    # Try slash command via -p
    usage_slash = info.slash_commands.get("usage")
    if usage_slash:
        try:
            cmd = [info.cli_command, "-p", usage_slash]
            # Cursor needs --trust to avoid workspace-trust prompt
            if backend == AIBackend.CURSOR:
                cmd.append("--trust")
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30,
            )
            output = result.stdout.strip() or result.stderr.strip()
            # Reject error responses (e.g. "Unknown skill: usage" from Claude)
            if (
                output
                and result.returncode == 0
                and "unknown skill" not in output.lower()
            ):
                return output
        except FileNotFoundError, subprocess.TimeoutExpired:
            pass

    # Fall back to dedicated usage_command
    if info.usage_command:
        try:
            result = subprocess.run(
                list(info.usage_command),
                capture_output=True,
                text=True,
                timeout=10,
            )
            output = result.stdout.strip() or result.stderr.strip()
            return output if output else None
        except FileNotFoundError, subprocess.TimeoutExpired:
            pass

    return None


def build_claude_sdk_kwargs(
    config: "AppConfig | None" = None,
    model: str | None = None,
) -> dict:
    """Return ``ClaudeAgentOptions`` kwargs for model, ``effort`` and ``thinking``.

    Centralizes the per-config translation so every Claude SDK call site
    stays consistent. ``model`` overrides the configured model, mirroring the
    ``model_override`` argument the subprocess path already honors, and is
    resolved through :func:`resolve_model_id` so an alias such as ``"opus"``
    reaches the SDK as a full model ID exactly as it does on the CLI.
    ``effort``/``thinking`` are omitted when left at their defaults so we
    don't pin parameters the user hasn't customized.
    """
    if config is None:
        config = load_config()
    kwargs: dict = {}
    selected_model = model or config.model
    if selected_model:
        kwargs["model"] = resolve_model_id(AIBackend.CLAUDE, selected_model)
    if config.effort and config.effort != DEFAULT_EFFORT:
        kwargs["effort"] = config.effort
    if config.thinking_mode == "adaptive":
        kwargs["thinking"] = {"type": "adaptive"}
    elif config.thinking_mode == "disabled":
        kwargs["thinking"] = {"type": "disabled"}
    return kwargs


def sdk_result_error(message: object) -> str | None:
    """Return the readable error carried by an SDK ``ResultMessage``, if any.

    On an API failure the CLI reports ``is_error=True`` with ``subtype="success"``
    and puts the real reason in ``result``; the exception the SDK raises
    afterwards only repeats the subtype ("Claude Code returned an error
    result: success"), so callers should prefer this text.
    """
    if not getattr(message, 'is_error', False):
        return None
    errors = getattr(message, 'errors', None) or []
    text = getattr(message, 'result', None) or "; ".join(errors)
    return text or str(getattr(message, 'subtype', '')) or None


def resolve_model_id(backend: AIBackend, alias_or_id: str) -> str:
    """Resolve a model alias to its full ID. Returns as-is if not an alias."""
    info = BACKENDS[backend]
    for m in info.models:
        if m.alias == alias_or_id:
            return m.id
    return alias_or_id


# ---------------------------------------------------------------------------
# Command builder
# ---------------------------------------------------------------------------


def _apply_mode(
    prompt: str,
    mode: str | None,
    info: BackendInfo,
) -> tuple[str, list[str]]:
    """Apply mode to prompt/flags. Returns (modified_prompt, extra_flags)."""
    if not mode:
        return prompt, []
    if mode in info.mode_flags:
        return prompt, list(info.mode_flags[mode])
    # Fallback: prepend instructions for backends without native mode support
    if mode == "ask":
        return (
            "Answer the following question without making any changes "
            f"to the codebase:\n\n{prompt}"
        ), []
    if mode == "plan":
        return (
            "Create a detailed implementation plan for the following. "
            f"Do not make any changes yet:\n\n{prompt}"
        ), []
    return prompt, []


def maybe_compress_prompt(prompt: str, config: "AppConfig | None" = None) -> str:
    """Compress a prompt if the user enabled ``compress_prompts``.

    Shared by the subprocess command builder and the SDK call sites so the
    setting behaves identically on both execution paths.
    """
    cfg = config if config is not None else load_config()
    if not cfg.compress_prompts:
        return prompt
    from skillnir.compressor import compress_prompt

    return compress_prompt(prompt).compressed


# Claude tool grants. Named here so pipelines declare intent instead of
# rewriting the built argv, and so the flag name lives in exactly one place.
DEFAULT_CLAUDE_TOOLS = "Read,Glob,Grep,Bash,Edit,Write"
WEB_ONLY_CLAUDE_TOOLS = "WebFetch,WebSearch"
# Research pipelines read untrusted web pages and return their findings on
# stdout, so a prompt-injected page must not reach a shell or the filesystem.
RESEARCH_CLAUDE_TOOLS = WEB_ONLY_CLAUDE_TOOLS
NO_CLAUDE_TOOLS = ""  # pure classification — no tools needed or wanted


def build_subprocess_command(
    backend: AIBackend,
    prompt: str,
    model: str | None = None,
    max_turns: int = 15,
    mode: str | None = None,
    compress: bool | None = None,
    allowed_tools: str | None = None,
) -> list[str]:
    """Build CLI command for the given backend.

    ``allowed_tools`` overrides the Claude tool grant (comma-separated, e.g.
    ``"Read,Write,WebFetch,WebSearch"``). Research pipelines need the web
    tools that the default grant omits; passing them here keeps the flag name
    in one place instead of rewriting the built argv.
    """
    if compress is None:
        compress = load_config().compress_prompts
    if compress:
        from skillnir.compressor import compress_prompt

        prompt = compress_prompt(prompt).compressed

    info = BACKENDS[backend]
    model_id = (
        resolve_model_id(backend, model)
        if model
        else resolve_model_id(backend, info.default_model)
    )
    prompt, extra_flags = _apply_mode(prompt, mode, info)

    if backend == AIBackend.CLAUDE:
        cfg = load_config()
        cmd = [
            info.cli_command,
            "-p",
            "--output-format",
            "stream-json",
            "--model",
            model_id,
            "--allowedTools",
            DEFAULT_CLAUDE_TOOLS if allowed_tools is None else allowed_tools,
            "--max-turns",
            str(max_turns),
            "--verbose",
        ]
        # Pass --effort only when user customized it; keeps default behavior
        # unchanged for users on the older default ("high" is implicit).
        # thinking_mode has no CLI equivalent (the SDK path applies it via
        # build_claude_sdk_kwargs); the CLI exposes --effort only.
        if cfg.effort and cfg.effort != DEFAULT_EFFORT:
            cmd += ["--effort", cfg.effort]
    elif backend == AIBackend.CURSOR:
        cmd = [
            info.cli_command,
            "-p",
            "--output-format",
            "stream-json",
            "--model",
            model_id,
            "--trust",
            "--sandbox",
            "disabled",
            "--force",
        ]
    elif backend == AIBackend.GEMINI:
        cmd = [
            info.cli_command,
            "-p",
            "--output-format",
            "stream-json",
            "--model",
            model_id,
            "--approval-mode",
            "yolo",
        ]
    elif backend == AIBackend.COPILOT:
        # Copilot uses --prompt <text> (not positional), so prompt goes inline.
        cmd = [
            info.cli_command,
            "--prompt",
            prompt,
            "--model",
            model_id,
            "--allow-all-tools",
            "--silent",
        ]
        return cmd + extra_flags
    else:
        raise ValueError(f"Unknown backend: {backend}")

    # Positional prompt goes after "--" to prevent content starting with
    # dashes from being misinterpreted as CLI flags.
    return cmd + extra_flags + ["--", prompt]


# ---------------------------------------------------------------------------
# Streaming subprocess runner
# ---------------------------------------------------------------------------


@dataclass
class StreamedRunResult:
    """Outcome of a streamed backend-CLI run."""

    returncode: int | None
    stderr: str
    timed_out: bool = False
    # The CLI reports a hit turn limit as a stream-json result on *stdout*
    # (subtype "error_max_turns"), not stderr — captured here so callers can
    # salvage partial output instead of treating the non-zero exit as a total
    # failure.
    max_turns_hit: bool = False


def _line_signals_max_turns(line: str) -> bool:
    """True when a stdout stream-json line reports the turn limit was reached.

    Matches both the machine subtype (``error_max_turns``) and the human text
    the CLI/SDK builds from it. A cheap substring check on the raw line avoids
    parsing every stream event just to look for this one signal.
    """
    lowered = line.lower()
    return "error_max_turns" in lowered or "maximum number of turns" in lowered


def run_streaming_command(
    cmd: list[str],
    backend: AIBackend,
    cwd: Path | str,
    on_progress: Callable | None = None,
    timeout: float = 600,
) -> StreamedRunResult:
    """Run a backend CLI, streaming stdout lines through ``parse_stream_line``.

    Both pipes are drained on daemon threads so ``timeout`` is a real
    wall-clock deadline: a CLI that hangs while keeping stdout open gets
    killed instead of blocking the reader loop forever. Raises
    ``FileNotFoundError`` when the executable is missing.
    """
    import threading

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(cwd),
    )

    stderr_chunks: list[str] = []
    # Written only by the stdout thread; read after join() (happens-before).
    max_turns_flag = {"hit": False}

    def _drain_stderr() -> None:
        for err_line in proc.stderr:
            stderr_chunks.append(err_line)

    def _drain_stdout() -> None:
        for line in proc.stdout:
            if not max_turns_flag["hit"] and _line_signals_max_turns(line):
                max_turns_flag["hit"] = True
            parse_stream_line(backend, line, on_progress)

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stdout_thread = threading.Thread(target=_drain_stdout, daemon=True)
    stderr_thread.start()
    stdout_thread.start()

    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        timed_out = True

    stdout_thread.join(timeout=5)
    stderr_thread.join(timeout=5)

    return StreamedRunResult(
        returncode=proc.returncode,
        stderr="".join(stderr_chunks),
        timed_out=timed_out,
        max_turns_hit=max_turns_flag["hit"],
    )


# ---------------------------------------------------------------------------
# Stream parsers
# ---------------------------------------------------------------------------


def parse_stream_line(
    backend: AIBackend,
    line: str,
    on_progress: Callable | None,
) -> None:
    """Parse a single stdout line from the backend CLI and emit progress."""
    if backend == AIBackend.COPILOT:
        _parse_text_line(line, on_progress)
    else:
        # Claude, Cursor, and Gemini use stream-json
        _parse_stream_json_line(line, on_progress, backend)


def _parse_stream_json_line(
    line: str,
    on_progress: Callable | None,
    backend: AIBackend | None = None,
) -> None:
    """Parse stream-json format (Claude / Gemini)."""
    from skillnir.generator import _emit

    if not line.strip():
        return
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return

    event_type = event.get("type", "")

    if event_type == "assistant":
        message = event.get("message", {})
        for block in message.get("content", []):
            if block.get("type") == "text":
                text = block.get("text", "")
                if text:
                    _emit(on_progress, "text", text)
            elif block.get("type") == "tool_use":
                name = block.get("name", "unknown")
                _emit(on_progress, "tool_use", f"Using {name}...", tool_name=name)
    elif event_type == "result":
        result_text = event.get("result", "")
        if result_text:
            _emit(on_progress, "result_text", result_text)
        usage = event.get("usage")
        if usage:
            _emit(on_progress, "usage", json.dumps(usage))
            # Record usage to session tracker for all backends
            try:
                from skillnir.usage import session_tracker

                backend_name = backend.value if backend else "cli"
                session_tracker.record(backend_name, usage)
            except Exception:
                pass


def _parse_text_line(
    line: str,
    on_progress: Callable | None,
) -> None:
    """Parse plain text output (Copilot)."""
    from skillnir.generator import _emit

    stripped = line.rstrip("\n")
    if stripped:
        _emit(on_progress, "text", stripped)
