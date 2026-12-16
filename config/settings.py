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
from pydantic import BaseModel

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
    sandbox_dir: Path = PROJECT_ROOT / "workspace" / "sandbox"
    outputs_dir: Path = PROJECT_ROOT / "workspace" / "outputs"
    skills_dir: Path = PROJECT_ROOT / "skills"
    data_dir: Path = PROJECT_ROOT / "data"
    memory_db_path: Path = PROJECT_ROOT / "data" / "sovereign_memory.db"

    docs_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "docs"
    three_d_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "3d"
    unity_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "unity"
    media_dir: Path = PROJECT_ROOT / "workspace" / "outputs" / "media"

    primary_provider: str = "gemini"
    max_self_heal_retries: int = 3
    request_timeout: float = 60.0

    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    local_llm_url: str = ""
    local_llm_model: str = "llama3.1"

    # --- Stage 2 -----------------------------------------------------
    colab_worker_url: str = ""
    blender_path: str = "blender"
    unity_path: str = "Unity"
    media_timeout: float = 300.0

    # --- sandbox guardrails ------------------------------------------
    sandbox_memory_mb: int = 512
    sandbox_cpu_seconds: int = 60
    sandbox_max_output_bytes: int = 65536

    gemini_model: str = "gemini-2.0-flash"
    groq_model: str = "llama-3.3-70b-versatile"
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct"

    # ---------------------------------------------------------------- paths
    def ensure_dirs(self) -> "Settings":
        """Create every runtime folder this system writes into."""
        for path in (
            self.project_root,
            self.workspace_dir,
            self.sandbox_dir,
            self.outputs_dir,
            self.skills_dir,
            self.data_dir,
            self.docs_dir,
            self.three_d_dir,
            self.unity_dir,
            self.media_dir,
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
            "primary_provider": _env_str("PRIMARY_PROVIDER", "gemini").lower() or "gemini",
            "max_self_heal_retries": _env_int("MAX_SELF_HEAL_RETRIES", 3),
            "sandbox_memory_mb": _env_int("SANDBOX_MEMORY_MB", 512),
            "sandbox_cpu_seconds": _env_int("SANDBOX_CPU_SECONDS", 60),
            "sandbox_max_output_bytes": _env_int("SANDBOX_MAX_OUTPUT_BYTES", 65536),
            "request_timeout": _env_float("REQUEST_TIMEOUT_SECONDS", 60.0),
            "gemini_api_key": _env_str("GEMINI_API_KEY"),
            "groq_api_key": _env_str("GROQ_API_KEY"),
            "openrouter_api_key": _env_str("OPENROUTER_API_KEY"),
            "local_llm_url": _env_str("LOCAL_LLM_URL", ""),
            "colab_worker_url": _env_str("COLAB_WORKER_URL", ""),
            "blender_path": _env_str("BLENDER_PATH", "blender") or "blender",
            "unity_path": _env_str("UNITY_PATH", "Unity") or "Unity",
            "local_llm_model": _env_str("LOCAL_LLM_MODEL", "llama3.1"),
            "gemini_model": _env_str("GEMINI_MODEL", "gemini-2.0-flash"),
            "groq_model": _env_str("GROQ_MODEL", "llama-3.3-70b-versatile"),
            "openrouter_model": _env_str(
                "OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct"
            ),
        }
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
