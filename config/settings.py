"""Central configuration for the sovereign-twin core.

One object owns every path and every knob the system reads. It builds the
runtime folders the first time it is loaded, so nothing downstream has to
guess whether ``workspace/sandbox`` exists.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"

#: Providers the router knows how to speak to, in the default fallback order.
PROVIDER_ORDER: tuple = ("gemini", "groq", "openrouter", "local")

PROVIDER_ENV_KEYS: Dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}


def _env_str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip()


def _env_int(name: str, default: int) -> int:
    raw = _env_str(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env_str(name).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_list(name: str) -> List[str]:
    """Comma-separated list, trimmed and de-duplicated, order preserved."""
    raw = _env_str(name)
    items: List[str] = []
    for part in raw.replace(";", ",").split(","):
        value = part.strip()
        if value and value not in items:
            items.append(value)
    return items


def _env_int_list(name: str) -> List[int]:
    numbers: List[int] = []
    for part in _env_list(name):
        try:
            value = int(part)
        except ValueError:
            continue
        if value not in numbers:
            numbers.append(value)
    return numbers


def _env_float(name: str, default: float) -> float:
    raw = _env_str(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


class Settings(BaseModel):
    """Every path and tunable the Stage 1 core uses."""

    project_root: Path = PROJECT_ROOT

    workspace_dir: Path = PROJECT_ROOT / "workspace"
    #: The root each team works inside when the operator names none. A team that
    #: only installs when a flag is passed is a team that silently does not exist.
    teams_dir: Path = PROJECT_ROOT / "workspace" / "teams"
    stage_dir: Path = PROJECT_ROOT / "workspace" / "teams" / "stage"
    education_dir: Path = PROJECT_ROOT / "workspace" / "teams" / "education"
    office_dir: Path = PROJECT_ROOT / "workspace" / "teams" / "office"
    marketing_dir: Path = PROJECT_ROOT / "workspace" / "teams" / "marketing"
    business_dir: Path = PROJECT_ROOT / "workspace" / "teams" / "business"
    sandbox_dir: Path = PROJECT_ROOT / "workspace" / "sandbox"
    outputs_dir: Path = PROJECT_ROOT / "workspace" / "outputs"
    skills_dir: Path = PROJECT_ROOT / "skills"
    data_dir: Path = PROJECT_ROOT / "data"
    memory_db_path: Path = PROJECT_ROOT / "data" / "sovereign_memory.db"
    #: His memory: a folder of markdown files he owns, not a blob in a database.
    # His memory is his, not the repository's: a fact he tells the twin must
    # never ride into git history on the next `git add -A`. It lives beside
    # the checkout, in a folder of its own, and `memory/` is ignored.
    memory_dir: Path = Path.home() / ".sovereign-twin" / "memory"

    # --- Phase 1: the Windows host agent ---------------------------------
    # Where the host agent may work. Empty means the workspace, which is the
    # allowlist; an entry here is a second folder he has decided the agent may
    # touch, and a protected system directory is refused even here.
    host_workspace_roots: List[str] = Field(default_factory=list)
    host_allow_read_outside: bool = False
    host_allow_network_paths: bool = False
    host_min_delete_depth: int = 2
    #: Every moderate action asks the owner. Off by default: editing a project
    #: file inside the workspace is the agent's ordinary job.
    host_require_approval_for_moderate: bool = False
    #: Elevation, registry, services, disks and credential reads. Phase 1 has no
    #: implementation behind any of them; this switch is the second lock.
    host_allow_privileged: bool = False
    host_allow_input: bool = True
    host_allowed_executables: List[str] = Field(default_factory=list)
    host_max_risk: str = "sensitive"
    host_backend: str = "auto"
    host_retries: int = 1
    host_evidence_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "host-evidence"
    host_command_max_timeout_s: float = 600.0
    host_command_output_bytes: int = 1048576
    host_allow_encoded_commands: bool = False
    host_command_ask_for_deletion: bool = True
    #: Written procedures - when they apply, the steps, the traps, how it ends.
    procedures_dir: Path = PROJECT_ROOT / "procedures"

    docs_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "docs"
    three_d_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "3d"
    unity_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "unity"
    media_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "media"

    primary_provider: str = "groq"
    max_self_heal_retries: int = 3
    request_timeout: float = 60.0
    #: How many times a model that emits a malformed tool call is asked again
    #: before the chain moves on. Groq's gpt-oss models do this every few calls.
    model_misfire_retries: int = 2

    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    local_llm_url: str = ""
    local_llm_model: str = "llama3.1"

    # --- Stage 2 -----------------------------------------------------
    colab_worker_url: str = ""
    blender_path: str = "blender"
    #: A bpy script runs with the host user's privileges; ast.parse checks its
    #: syntax and nothing else. True keeps the old behaviour (run it, say so);
    #: false saves and checks the script but refuses to execute it.
    blender_allow_unsandboxed_scripts: bool = True
    #: The same for Unity: a batch run executes the project's editor scripts.
    unity_allow_unsandboxed_scripts: bool = True
    unity_path: str = "Unity"
    media_timeout: float = 300.0

    # --- sandbox guardrails ------------------------------------------
    sandbox_memory_mb: int = 512
    sandbox_cpu_seconds: int = 60
    sandbox_max_output_bytes: int = 65536

    # --- Stage 3: sandbox backend ------------------------------------
    sandbox_backend: str = "process"
    sandbox_docker_image: str = "sovereign-twin-sandbox:latest"
    sandbox_docker_network: str = ""
    sandbox_pids_limit: int = 128
    sandbox_cpus: float = 1.0
    sandbox_tmpfs_mb: int = 64
    docker_path: str = "docker"

    # --- Stage 3: GitHub connector -----------------------------------
    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    github_allowed_owners: List[str] = []
    github_default_repo: str = ""
    github_timeout: float = 30.0

    # --- Stage 3: Gmail connector ------------------------------------
    gmail_credentials_path: str = ""
    gmail_token_path: str = ""
    gmail_api_url: str = "https://gmail.googleapis.com"
    gmail_token_url: str = "https://oauth2.googleapis.com/token"
    gmail_require_draft_approval: bool = True
    gmail_allowed_recipients: List[str] = []
    gmail_max_body_chars: int = 8000
    gmail_timeout: float = 30.0

    # --- Stage 3: Telegram daemon ------------------------------------
    telegram_bot_token: str = ""
    telegram_api_url: str = "https://api.telegram.org"
    telegram_allowed_user_ids: List[int] = []
    telegram_poll_timeout: int = 30
    telegram_max_message_chars: int = 4096

    # --- Phase 4A: encrypted credential vault -------------------------
    vault_path: Path = PROJECT_ROOT / "data" / "credentials.vault"
    #: Never printed, never logged, never in a repr: see Field(repr=False).
    #: Excluded from repr AND from model_dump(): it must not travel in a log,
    #: a config dump or an observation payload.
    vault_master_key: str = Field(default="", repr=False, exclude=True)
    vault_kdf_iterations: int = 600_000

    # --- Phase 4B: browser operator and file delivery -----------------
    browser_headless: bool = True
    browser_viewport: str = "1280x800"
    browser_locale: str = "en-US"
    browser_timezone: str = "UTC"
    #: The zone the machine running the host agent is in, when a deployment wants to
    #: state it rather than have it read from the operating system. Empty means "ask
    #: the machine": the Windows API on Windows, TZ or /etc/localtime elsewhere.
    host_timezone: str = ""
    browser_proxy: str = ""
    browser_user_agent: str = ""
    browser_action_timeout_ms: int = 15000
    browser_navigation_timeout_ms: int = 30000
    #: Only ever for a fixture served on 127.0.0.1: it lets the SSRF guardrail
    #: allow loopback. The cloud metadata address stays blocked either way.
    browser_allow_local_test_urls: bool = False
    #: Empty means "any public host". A non-empty list is the allowlist.
    browser_allowed_domains: List[str] = []
    #: Domains where a stored password may be filled without a fresh approval.
    browser_auto_login_domains: List[str] = []
    browser_approval_ttl_seconds: float = 300.0
    browser_observation_budget: int = 6000
    browser_max_download_bytes: int = 104_857_600
    browser_download_dir: str = ""
    browser_session_state_path: str = ""
    staging_dir: Path = PROJECT_ROOT / "workspace" / "staging"
    artifact_store_dir: Path = PROJECT_ROOT / "workspace" / "artifacts"
    delivery_max_direct_bytes: int = 25 * 1024 * 1024
    delivery_max_total_bytes: int = 100 * 1024 * 1024

    #: The API answered 404 for gemini-2.0-flash on 2025-12-21 and named
    #: models/gemini-3.8-flash in its own error. A dead default fails before the
    #: free tier is even reached, so the default is the name the API gives.
    gemini_model: str = "gemini-3.8-flash"
    #: Which model answers which tier. Empty means no tiering: every task goes to
    #: the chain in its configured order. Both must be models the key actually
    #: serves - scripts/tier_probe.py is how that was decided, not the name.
    gemini_light_model: str = "gemini-3.5-flash-lite"
    # Checked against Google's own model list on 2026-12-21
    # (https://ai.google.dev/gemini-api/docs/models): "gemini-3.5-flash" is not
    # in it - the 3.5 line has only a Flash-Lite - so the deep tier pointed at
    # a model that does not exist. The Pro preview is the reasoning model the
    # page actually lists.
    gemini_deep_model: str = "gemini-3.1-pro-preview"
    #: Groq answered 404 for llama-3.3-70b-versatile, llama-3.1-8b-instant and
    #: moonshotai/kimi-k2-instruct on 2025-12-21. openai/gpt-oss-120b answered the
    #: real request end to end, so it is the name the default carries.
    groq_model: str = "openai/gpt-oss-120b"
    #: OpenRouter answered 404 for the :free variants of llama-3.3 and deepseek on
    #: 2025-12-21 and for llama-3.3 itself without a :free suffix it bills credits.
    #: nvidia/nemotron-3.5-super-vl:free answered a real planning call for nothing.
    openrouter_model: str = "nvidia/nemotron-3.5-super-vl:free"

    # ---------------------------------------------------------------- paths
    def ensure_dirs(self) -> "Settings":
        """Create every runtime folder this system writes into."""
        for path in (
            self.project_root,
            self.workspace_dir,
            self.teams_dir,
            self.stage_dir,
            self.education_dir,
            self.office_dir,
            self.marketing_dir,
            self.business_dir,
            self.sandbox_dir,
            self.outputs_dir,
            self.skills_dir,
            self.data_dir,
            self.docs_dir,
            self.three_d_dir,
            self.unity_dir,
            self.media_dir,
            self.staging_dir,
            self.artifact_store_dir,
        ):
            Path(path).mkdir(parents=True, exist_ok=True)
        Path(self.memory_db_path).parent.mkdir(parents=True, exist_ok=True)
        return self

    # ------------------------------------------------------------ providers
    def api_key_for(self, provider: str) -> str:
        provider = (provider or "").lower()
        if provider == "gemini":
            return self.gemini_api_key
        if provider == "groq":
            return self.groq_api_key
        if provider == "openrouter":
            return self.openrouter_api_key
        return ""

    def model_for(self, provider: str) -> str:
        provider = (provider or "").lower()
        if provider == "gemini":
            return self.gemini_model
        if provider == "groq":
            return self.groq_model
        if provider == "openrouter":
            return self.openrouter_model
        if provider == "local":
            return self.local_llm_model
        return ""

    def is_provider_configured(self, provider: str) -> bool:
        provider = (provider or "").lower()
        if provider == "local":
            return bool(self.local_llm_url)
        return bool(self.api_key_for(provider))

    def provider_chain(self) -> List[str]:
        """Configured providers, primary first, then the fallback chain."""
        chain: List[str] = []
        primary = (self.primary_provider or "").lower()
        if primary and primary not in PROVIDER_ORDER:
            raise ValueError(
                f"PRIMARY_PROVIDER={primary!r} is not one of {', '.join(PROVIDER_ORDER)}"
            )
        if primary:
            chain.append(primary)
        for provider in PROVIDER_ORDER:
            if provider not in chain:
                chain.append(provider)
        return [p for p in chain if self.is_provider_configured(p)]

    # ------------------------------------------------------------- stage 3
    def github_configured(self) -> bool:
        return bool(self.github_token)

    def gmail_configured(self) -> bool:
        return bool(self.gmail_credentials_path and self.gmail_token_path)

    def telegram_configured(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_allowed_user_ids)

    def vault_configured(self) -> bool:
        """True when a master key is present. Never reports the key itself."""
        return bool(self.vault_master_key)

    def docker_backend(self) -> bool:
        return str(self.sandbox_backend or "").lower() == "docker"

    # ---------------------------------------------------------------- load
    @classmethod
    def load(
        cls,
        env_file: Optional[Any] = None,
        overrides: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> "Settings":
        """Read the environment (and optional .env), then build the settings.

        Explicit keyword overrides win over the environment, which is what the
        test suite uses to point the whole system at a temporary folder.
        """
        env_path = Path(env_file) if env_file is not None else DEFAULT_ENV_FILE
        if env_path and Path(env_path).is_file():
            load_dotenv(env_path, override=False)

        data: Dict[str, Any] = {
            "primary_provider": _env_str("PRIMARY_PROVIDER", "groq").lower() or "groq",
            "max_self_heal_retries": _env_int("MAX_SELF_HEAL_RETRIES", 3),
            "sandbox_memory_mb": _env_int("SANDBOX_MEMORY_MB", 512),
            "sandbox_cpu_seconds": _env_int("SANDBOX_CPU_SECONDS", 60),
            "sandbox_max_output_bytes": _env_int("SANDBOX_MAX_OUTPUT_BYTES", 65536),
            "host_workspace_roots": _env_list("HOST_WORKSPACE_ROOTS"),
            "host_allow_read_outside": _env_bool("HOST_ALLOW_READ_OUTSIDE", False),
            "host_allow_network_paths": _env_bool("HOST_ALLOW_NETWORK_PATHS", False),
            "host_min_delete_depth": _env_int("HOST_MIN_DELETE_DEPTH", 2),
            "host_require_approval_for_moderate": _env_bool("HOST_REQUIRE_APPROVAL_FOR_MODERATE", False),
            "host_allow_privileged": _env_bool("HOST_ALLOW_PRIVILEGED", False),
            "host_allow_input": _env_bool("HOST_ALLOW_INPUT", True),
            "host_allowed_executables": _env_list("HOST_ALLOWED_EXECUTABLES"),
            "host_max_risk": _env_str("HOST_MAX_RISK", "sensitive") or "sensitive",
            "host_backend": _env_str("HOST_BACKEND", "auto") or "auto",
            "host_retries": _env_int("HOST_RETRIES", 1),
            "host_command_max_timeout_s": _env_float("HOST_COMMAND_MAX_TIMEOUT_S", 600.0),
            "host_command_output_bytes": _env_int("HOST_COMMAND_OUTPUT_BYTES", 1048576),
            "host_allow_encoded_commands": _env_bool("HOST_ALLOW_ENCODED_COMMANDS", False),
            "host_command_ask_for_deletion": _env_bool("HOST_COMMAND_ASK_FOR_DELETION", True),
            "request_timeout": _env_float("REQUEST_TIMEOUT_SECONDS", 60.0),
            "model_misfire_retries": _env_int("MODEL_MISFIRE_RETRIES", 2),
            "gemini_api_key": _env_str("GEMINI_API_KEY"),
            "groq_api_key": _env_str("GROQ_API_KEY"),
            "openrouter_api_key": _env_str("OPENROUTER_API_KEY"),
            "local_llm_url": _env_str("LOCAL_LLM_URL", ""),
            "colab_worker_url": _env_str("COLAB_WORKER_URL", ""),
            "blender_path": _env_str("BLENDER_PATH", "blender") or "blender",
            "blender_allow_unsandboxed_scripts": _env_bool("BLENDER_ALLOW_UNSANDBOXED_SCRIPTS", True),
            "unity_allow_unsandboxed_scripts": _env_bool("UNITY_ALLOW_UNSANDBOXED_SCRIPTS", True),
            "unity_path": _env_str("UNITY_PATH", "Unity") or "Unity",
            "local_llm_model": _env_str("LOCAL_LLM_MODEL", "llama3.1"),
            "gemini_model": _env_str("GEMINI_MODEL", "gemini-3.8-flash"),
            "gemini_light_model": _env_str("GEMINI_LIGHT_MODEL", "gemini-3.5-flash-lite"),
            "gemini_deep_model": _env_str("GEMINI_DEEP_MODEL", "gemini-3.1-pro-preview"),
            "groq_model": _env_str("GROQ_MODEL", "openai/gpt-oss-120b"),
            "openrouter_model": _env_str(
                "OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free"
            ),
            # Stage 3
            "sandbox_backend": _env_str("SANDBOX_BACKEND", "process").lower() or "process",
            "sandbox_docker_image": _env_str(
                "SANDBOX_DOCKER_IMAGE", "sovereign-twin-sandbox:latest"
            )
            or "sovereign-twin-sandbox:latest",
            "sandbox_docker_network": _env_str("SANDBOX_DOCKER_NETWORK", ""),
            "sandbox_pids_limit": _env_int("SANDBOX_PIDS_LIMIT", 128),
            "sandbox_cpus": _env_float("SANDBOX_CPUS", 1.0),
            "sandbox_tmpfs_mb": _env_int("SANDBOX_TMPFS_MB", 64),
            "docker_path": _env_str("DOCKER_PATH", "docker") or "docker",
            "github_token": _env_str("GITHUB_TOKEN", ""),
            "github_api_url": _env_str("GITHUB_API_URL", "https://api.github.com")
            or "https://api.github.com",
            "github_allowed_owners": _env_list("GITHUB_ALLOWED_OWNERS"),
            "github_default_repo": _env_str("GITHUB_DEFAULT_REPO", ""),
            "github_timeout": _env_float("GITHUB_TIMEOUT_SECONDS", 30.0),
            "gmail_credentials_path": _env_str("GMAIL_CREDENTIALS_PATH", ""),
            "gmail_token_path": _env_str("GMAIL_TOKEN_PATH", ""),
            "gmail_api_url": _env_str("GMAIL_API_URL", "https://gmail.googleapis.com")
            or "https://gmail.googleapis.com",
            "gmail_token_url": _env_str(
                "GMAIL_TOKEN_URL", "https://oauth2.googleapis.com/token"
            )
            or "https://oauth2.googleapis.com/token",
            "gmail_require_draft_approval": _env_bool("GMAIL_REQUIRE_DRAFT_APPROVAL", True),
            "gmail_allowed_recipients": _env_list("GMAIL_ALLOWED_RECIPIENTS"),
            "gmail_max_body_chars": _env_int("GMAIL_MAX_BODY_CHARS", 8000),
            "gmail_timeout": _env_float("GMAIL_TIMEOUT_SECONDS", 30.0),
            "telegram_bot_token": _env_str("TELEGRAM_BOT_TOKEN", ""),
            "telegram_api_url": _env_str("TELEGRAM_API_URL", "https://api.telegram.org")
            or "https://api.telegram.org",
            "telegram_allowed_user_ids": _env_int_list("TELEGRAM_ALLOWED_USER_IDS"),
            "telegram_poll_timeout": _env_int("TELEGRAM_POLL_TIMEOUT", 30),
            "telegram_max_message_chars": _env_int("TELEGRAM_MAX_MESSAGE_CHARS", 4096),
            # Phase 4A
            "vault_master_key": _env_str("VAULT_MASTER_KEY", ""),
            "vault_kdf_iterations": _env_int("VAULT_KDF_ITERATIONS", 600_000),
            # Phase 4B
            "browser_headless": _env_bool("BROWSER_HEADLESS", True),
            "browser_viewport": _env_str("BROWSER_VIEWPORT", "1280x800") or "1280x800",
            "browser_locale": _env_str("BROWSER_LOCALE", "en-US") or "en-US",
            "browser_timezone": _env_str("BROWSER_TIMEZONE", "UTC") or "UTC",
            "host_timezone": _env_str("HOST_TIMEZONE", "") or "",
            "browser_proxy": _env_str("BROWSER_PROXY", ""),
            "browser_user_agent": _env_str("BROWSER_USER_AGENT", ""),
            "browser_action_timeout_ms": _env_int("BROWSER_ACTION_TIMEOUT_MS", 15000),
            "browser_navigation_timeout_ms": _env_int("BROWSER_NAVIGATION_TIMEOUT_MS", 30000),
            "browser_allow_local_test_urls": _env_bool("BROWSER_ALLOW_LOCAL_TEST_URLS", False),
            "browser_allowed_domains": _env_list("BROWSER_ALLOWED_DOMAINS"),
            "browser_auto_login_domains": _env_list("BROWSER_AUTO_LOGIN_DOMAINS"),
            "browser_approval_ttl_seconds": _env_float("BROWSER_APPROVAL_TTL_SECONDS", 300.0),
            "browser_observation_budget": _env_int("BROWSER_OBSERVATION_BUDGET", 6000),
            "browser_max_download_bytes": _env_int("BROWSER_MAX_DOWNLOAD_BYTES", 104_857_600),
            "browser_download_dir": _env_str("BROWSER_DOWNLOAD_DIR", ""),
            "delivery_max_direct_bytes": _env_int("DELIVERY_MAX_DIRECT_BYTES", 25 * 1024 * 1024),
            "delivery_max_total_bytes": _env_int("DELIVERY_MAX_TOTAL_BYTES", 100 * 1024 * 1024),
        }
        vault_env = _env_str("VAULT_PATH", "")
        if vault_env:
            data["vault_path"] = Path(vault_env)
        if overrides:
            data.update(overrides)
        data.update(kwargs)

        # Keep the derived paths coherent when only the roots are overridden.
        if "workspace_dir" in data:
            workspace = Path(data["workspace_dir"])
            data.setdefault("sandbox_dir", workspace / "sandbox")
            data.setdefault("outputs_dir", workspace / "outputs")
        if "data_dir" in data:
            data_dir = Path(data["data_dir"])
            data.setdefault("memory_db_path", data_dir / "sovereign_memory.db")
        data_dir = Path(data.get("data_dir", PROJECT_ROOT / "data"))
        if not data.get("vault_path"):
            data["vault_path"] = data_dir / "credentials.vault"
        workspace = Path(data.get("workspace_dir", PROJECT_ROOT / "workspace"))
        data.setdefault("staging_dir", workspace / "staging")
        data.setdefault("artifact_store_dir", workspace / "artifacts")
        if not data.get("browser_session_state_path"):
            data["browser_session_state_path"] = str(data_dir / "browser_state.enc")
        outputs = Path(data.get("outputs_dir", PROJECT_ROOT / "workspace" / "outputs"))
        for key, sub in (
            ("docs_dir", "docs"),
            ("three_d_dir", "3d"),
            ("unity_dir", "unity"),
            ("media_dir", "media"),
        ):
            data.setdefault(key, outputs / sub)

        settings = cls(**data)
        return settings.ensure_dirs()
