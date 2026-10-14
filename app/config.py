"""Central configuration.

Every setting can be supplied through an environment variable or the `.env`
file at the project root (see `.env.example`). Paths are resolved relative to
the project root so the app behaves the same no matter which directory
uvicorn is launched from.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Security -----------------------------------------------------------
    # Every endpoint except /health requires `X-API-Key: <api_key>`.
    # If unset, the API refuses to serve requests (fail closed).
    api_key: str | None = None

    # Demo mode (python -m app.demo): scripted LLM + simulated AWS. See app/demo.py.
    demo_mode: bool = False

    # --- LLM / embeddings ---------------------------------------------------
    google_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    embedding_model: str = "models/gemini-embedding-001"
    llm_temperature: float = 0.0

    # --- AWS ----------------------------------------------------------------
    aws_region: str = "us-east-1"
    # Optional: approved templates + plan output are archived here.
    s3_bucket_name: str | None = None
    # Optional but recommended: remote Terraform state with locking.
    tf_state_bucket: str | None = None
    tf_lock_table: str | None = None

    # --- Generation pipeline ------------------------------------------------
    max_repair_attempts: int = 3          # LLM fix-up rounds after the first draft
    retrieval_k: int = 4                  # similar examples pulled from the KB
    # If a validation tool (terraform / cfn-lint / checkov) is missing:
    #   true  -> generation fails closed (recommended)
    #   false -> the check is reported as "unavailable" and skipped
    strict_tooling: bool = True

    # --- Tooling ------------------------------------------------------------
    terraform_bin: str = "terraform"
    checkov_bin: str = "checkov"
    cfn_lint_bin: str = "cfn-lint"
    validate_timeout_seconds: int = 300
    plan_timeout_seconds: int = 900
    apply_timeout_seconds: int = 3600

    # --- Storage ------------------------------------------------------------
    data_dir: Path = PROJECT_ROOT / "data"
    knowledge_dir: Path = PROJECT_ROOT / "knowledge"
    prompts_dir: Path = PROJECT_ROOT / "prompts"
    policy_dir: Path = PROJECT_ROOT / "policies"
    # Shared provider cache, so `terraform init` doesn't re-download the
    # ~150 MB AWS provider for every generation attempt.
    tf_plugin_cache: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "cloudforge.db"

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def tf_plugin_cache_dir(self) -> Path:
        return self.tf_plugin_cache or self.data_dir / "tf-plugin-cache"

    @property
    def checkov_custom_checks_dir(self) -> Path:
        return self.policy_dir / "checkov"

    @property
    def enforced_checks_file(self) -> Path:
        return self.policy_dir / "enforced_checks.yaml"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.runs_dir, self.chroma_dir, self.tf_plugin_cache_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
