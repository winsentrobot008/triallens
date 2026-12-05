"""TrialLens runtime configuration.

All paths are anchored to the product directory so the app can be moved or
deployed without repository-root assumptions. Secrets are only read from the
process environment and never logged.
"""

from __future__ import annotations

import os
import secrets
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

PRODUCT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PRODUCT_DIR / "data"
DEFAULT_STATIC_DIR = PRODUCT_DIR / "app" / "static"
DEFAULT_ENGINE_DIR = PRODUCT_DIR / "engine"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_list(name: str) -> list[str]:
    raw = _env(name)
    return [item.strip() for item in raw.split(",") if item.strip()]


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _load_or_create_secret(data_dir: Path) -> str:
    configured = _env("TRIALLENS_COOKIE_SECRET")
    if configured:
        return configured
    if _env("TRIALLENS_ENV", "development") == "production":
        raise RuntimeError("TRIALLENS_COOKIE_SECRET is required in production")
    data_dir.mkdir(parents=True, exist_ok=True)
    secret_file = data_dir / ".cookie_secret"
    if secret_file.exists():
        return secret_file.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(48)
    secret_file.write_text(value, encoding="utf-8")
    return value


@dataclass(frozen=True)
class Settings:
    env: str = field(default_factory=lambda: _env("TRIALLENS_ENV", "development"))
    host: str = field(default_factory=lambda: _env("TRIALLENS_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("TRIALLENS_PORT", 8095))
    public_base_url: str = field(
        default_factory=lambda: _env("TRIALLENS_PUBLIC_BASE_URL", "http://127.0.0.1:8095").rstrip("/")
    )
    data_dir: Path = field(default_factory=lambda: Path(_env("TRIALLENS_DATA_DIR", str(DEFAULT_DATA_DIR))))
    db_path: Path = field(
        default_factory=lambda: Path(_env("TRIALLENS_DB_PATH", str(DEFAULT_DATA_DIR / "triallens.sqlite3")))
    )
    database_url: str = field(default_factory=lambda: _env("TRIALLENS_DATABASE_URL"))
    work_dir: Path = field(
        default_factory=lambda: Path(_env("TRIALLENS_WORK_DIR", str(Path(tempfile.gettempdir()) / "triallens-work")))
    )
    storage_driver: str = field(default_factory=lambda: _env("TRIALLENS_STORAGE_DRIVER", "local").lower())
    allow_local_storage: bool = field(
        default_factory=lambda: _env_bool("TRIALLENS_ALLOW_LOCAL_STORAGE", False)
    )
    storage_root: Path = field(
        default_factory=lambda: Path(_env("TRIALLENS_STORAGE_ROOT", str(Path(_env("TRIALLENS_DATA_DIR", str(DEFAULT_DATA_DIR))))))
    )
    s3_bucket: str = field(default_factory=lambda: _env("TRIALLENS_S3_BUCKET"))
    s3_endpoint: str = field(default_factory=lambda: _env("TRIALLENS_S3_ENDPOINT"))
    s3_region: str = field(default_factory=lambda: _env("TRIALLENS_S3_REGION", "auto"))
    s3_access_key_id: str = field(default_factory=lambda: _env("TRIALLENS_S3_ACCESS_KEY_ID"))
    s3_secret_access_key: str = field(default_factory=lambda: _env("TRIALLENS_S3_SECRET_ACCESS_KEY"))
    s3_prefix: str = field(default_factory=lambda: _env("TRIALLENS_S3_PREFIX", "triallens").strip("/"))
    s3_force_path_style: bool = field(default_factory=lambda: _env_bool("TRIALLENS_S3_FORCE_PATH_STYLE", False))
    engine_memory_mb: int = field(default_factory=lambda: _env_int("TRIALLENS_ENGINE_MEMORY_MB", 2048))
    static_dir: Path = field(default_factory=lambda: Path(_env("TRIALLENS_STATIC_DIR", str(DEFAULT_STATIC_DIR))))
    engine_dir: Path = field(default_factory=lambda: Path(_env("TRIALLENS_ENGINE_DIR", str(DEFAULT_ENGINE_DIR))))
    node_bin: str = field(default_factory=lambda: _env("TRIALLENS_NODE_BIN", "node"))
    engine_timeout_seconds: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_ENGINE_TIMEOUT_SECONDS", 300), 30, 600)
    )
    queue_max_wait_seconds: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_QUEUE_MAX_WAIT_SECONDS", 900), 120, 1800)
    )
    shutdown_grace_seconds: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_SHUTDOWN_GRACE_SECONDS", 30), 5, 600)
    )
    engine_headless: bool = field(default_factory=lambda: _env_bool("TRIALLENS_ENGINE_HEADLESS", True))
    queue_mode: str = field(
        default_factory=lambda: (_env("TRIALLENS_QUEUE_MODE", "inline").lower() or "inline")
    )

    llm_api_key: str = field(
        default_factory=lambda: _env("TRIALLENS_LLM_API_KEY") or _env("DEEPSEEK_API_KEY")
    )
    llm_base_url: str = field(
        default_factory=lambda: (_env("TRIALLENS_LLM_BASE_URL") or _env("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    )
    llm_model: str = field(
        default_factory=lambda: _env("TRIALLENS_LLM_MODEL") or _env("DEEPSEEK_MODEL") or "deepseek-chat"
    )
    llm_timeout_seconds: int = field(default_factory=lambda: _env_int("TRIALLENS_LLM_TIMEOUT_SECONDS", 90))
    llm_max_output_tokens: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_LLM_MAX_OUTPUT_TOKENS", 2200), 128, 4000)
    )

    vision_api_key: str = field(default_factory=lambda: _env("TRIALLENS_VISION_API_KEY"))
    vision_base_url: str = field(default_factory=lambda: _env("TRIALLENS_VISION_BASE_URL").rstrip("/"))
    vision_model: str = field(default_factory=lambda: _env("TRIALLENS_VISION_MODEL"))
    vision_timeout_seconds: int = field(default_factory=lambda: _env_int("TRIALLENS_VISION_TIMEOUT_SECONDS", 120))

    ffmpeg_path: str = field(default_factory=lambda: _env("TRIALLENS_FFMPEG", "ffmpeg"))

    admin_username: str = field(default_factory=lambda: _env("TRIALLENS_ADMIN_USERNAME").lower())
    admin_password: str = field(default_factory=lambda: _env("TRIALLENS_ADMIN_PASSWORD"))
    cookie_secret: str = field(default_factory=lambda: _load_or_create_secret(Path(_env("TRIALLENS_DATA_DIR", str(DEFAULT_DATA_DIR)))))

    free_trials_per_visitor: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_FREE_TRIALS_PER_VISITOR", 1), 0, 3)
    )
    free_trials_per_ip_day: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_FREE_TRIALS_PER_IP_DAY", 3), 0, 20)
    )
    daily_trial_cap: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_DAILY_TRIAL_CAP", 40), 0, 200)
    )
    feedback_daily_cap: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_FEEDBACK_DAILY_CAP", 200), 1, 2000)
    )
    max_concurrent_jobs: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_MAX_CONCURRENT_JOBS", 1), 1, 4)
    )
    report_retention_days: int = field(default_factory=lambda: _env_int("TRIALLENS_REPORT_RETENTION_DAYS", 30))
    cleanup_interval_seconds: int = field(
        default_factory=lambda: _env_int("TRIALLENS_CLEANUP_INTERVAL_SECONDS", 6 * 3600)
    )
    max_upload_mb: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_MAX_UPLOAD_MB", 50), 1, 50)
    )
    followup_max_rounds: int = field(default_factory=lambda: _env_int("TRIALLENS_FOLLOWUP_MAX_ROUNDS", 5))
    followup_max_question_chars: int = field(default_factory=lambda: _env_int("TRIALLENS_FOLLOWUP_MAX_QUESTION_CHARS", 500))
    followup_rate_per_hour: int = field(default_factory=lambda: _env_int("TRIALLENS_FOLLOWUP_RATE_PER_HOUR", 20))
    followup_max_output_tokens: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_FOLLOWUP_MAX_OUTPUT_TOKENS", 700), 64, 1200)
    )
    joint_max_personas: int = field(default_factory=lambda: _env_int("TRIALLENS_JOINT_MAX_PERSONAS", 3))
    joint_default_personas: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            _env_list("TRIALLENS_JOINT_DEFAULT_PERSONAS")
            or ["impatient-newbie", "paid-buyer", "skeptical-veteran"]
        )
    )
    joint_comparison_max_tokens: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_JOINT_COMPARISON_MAX_TOKENS", 1400), 128, 2000)
    )

    stripe_publishable_key: str = field(default_factory=lambda: _env("TRIALLENS_STRIPE_PUBLISHABLE_KEY"))
    stripe_secret_key: str = field(default_factory=lambda: _env("TRIALLENS_STRIPE_SECRET_KEY"))
    stripe_webhook_secret: str = field(default_factory=lambda: _env("TRIALLENS_STRIPE_WEBHOOK_SECRET"))
    paypal_client_id: str = field(default_factory=lambda: _env("TRIALLENS_PAYPAL_CLIENT_ID"))
    paypal_client_secret: str = field(default_factory=lambda: _env("TRIALLENS_PAYPAL_CLIENT_SECRET"))
    paypal_api_url: str = field(
        default_factory=lambda: (
            _env("TRIALLENS_PAYPAL_API_URL") or "https://api-m.paypal.com"
        ).rstrip("/")
    )
    payments_ready: bool = field(default_factory=lambda: _env_bool("TRIALLENS_PAYMENTS_READY", False))
    x402_address: str = field(default_factory=lambda: _env("TRIALLENS_X402_ADDRESS"))
    x402_price_usdt: str = field(default_factory=lambda: _env("TRIALLENS_X402_PRICE_USDT", "2.50"))
    api_keys: tuple[str, ...] = field(default_factory=lambda: tuple(_env_list("TRIALLENS_API_KEYS")))

    ip_hash_salt: str = field(default_factory=lambda: _env("TRIALLENS_IP_HASH_SALT") or "triallens-local-salt")
    trust_proxy: bool = field(default_factory=lambda: _env_bool("TRIALLENS_TRUST_PROXY", False))

    smtp_host: str = field(default_factory=lambda: _env("TRIALLENS_SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: _clamp(_env_int("TRIALLENS_SMTP_PORT", 587), 1, 65535))
    smtp_user: str = field(default_factory=lambda: _env("TRIALLENS_SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("TRIALLENS_SMTP_PASSWORD"))
    smtp_from: str = field(
        default_factory=lambda: _env("TRIALLENS_SMTP_FROM") or "TrialLens <no-reply@008ai.online>"
    )
    smtp_starttls: bool = field(default_factory=lambda: _env_bool("TRIALLENS_SMTP_STARTTLS", True))
    smtp_timeout_seconds: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_SMTP_TIMEOUT_SECONDS", 10), 3, 60)
    )
    magic_link_ttl_minutes: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_MAGIC_LINK_TTL_MINUTES", 15), 5, 60)
    )
    account_session_days: int = field(
        default_factory=lambda: _clamp(_env_int("TRIALLENS_ACCOUNT_SESSION_DAYS", 30), 1, 365)
    )

    @property
    def smtp_ready(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def admin_ready(self) -> bool:
        return bool(self.admin_username and self.admin_password)

    @property
    def stripe_ready(self) -> bool:
        return bool(self.stripe_secret_key)

    @property
    def paypal_ready(self) -> bool:
        return bool(self.paypal_client_id and self.paypal_client_secret)

    @property
    def llm_ready(self) -> bool:
        return bool(self.llm_api_key and self.llm_base_url and self.llm_model)

    @property
    def vision_ready(self) -> bool:
        return bool(self.vision_api_key and self.vision_base_url and self.vision_model)

    @property
    def secure_cookies(self) -> bool:
        return self.public_base_url.startswith("https://")


def validate_production_settings(settings: Settings) -> None:
    """Fail closed when production would lose data or break sessions on restart."""
    if settings.env != "production":
        return
    problems: list[str] = []
    if not settings.database_url.startswith(("postgres://", "postgresql://")):
        problems.append("TRIALLENS_DATABASE_URL must point at Postgres")
    if settings.storage_driver not in {"s3", "r2"}:
        # Local disk storage is allowed only when the operator opts in
        # explicitly; cloud deployments stay fail-closed by default.
        if not (settings.storage_driver == "local" and settings.allow_local_storage):
            problems.append("TRIALLENS_STORAGE_DRIVER must be s3 or r2")
    elif not settings.s3_bucket:
        problems.append("TRIALLENS_S3_BUCKET is required")
    if not settings.public_base_url.startswith("https://"):
        problems.append("TRIALLENS_PUBLIC_BASE_URL must be HTTPS")
    if settings.ip_hash_salt in {"", "triallens-local-salt"}:
        problems.append("TRIALLENS_IP_HASH_SALT must be set")
    if settings.payments_ready and not (settings.stripe_ready or settings.paypal_ready):
        problems.append("TRIALLENS_PAYMENTS_READY requires Stripe or PayPal credentials")
    if settings.queue_mode not in {"inline", "worker"}:
        problems.append("TRIALLENS_QUEUE_MODE must be inline or worker")
    if problems:
        raise RuntimeError(
            "TrialLens production configuration is invalid: " + "; ".join(problems)
        )


def get_settings() -> Settings:
    return Settings()
