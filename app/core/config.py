from dataclasses import dataclass
import os
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SupabaseStorageSettings:
    SUPABASE_URL: str | None = None
    SUPABASE_SERVICE_ROLE_KEY: str | None = None
    SUPABASE_STORAGE_BUCKET: str = "uploads"


@dataclass(frozen=True)
class EmailSettings:
    RESEND_API_KEY: str | None = None
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_USE_TLS: bool = True
    EMAIL_FROM: str | None = None
    ADMIN_EMAIL: str | None = None
    LOJISTA_EMAIL: str | None = None


@dataclass(frozen=True)
class StoreBrandSettings:
    STORE_LOGO_URL: str | None = None
    STORE_NAME: str = "WM Imports"


DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
)
CORS_ORIGIN_REGEX = r"https://.*\.vercel\.app"


def get_supabase_storage_settings() -> SupabaseStorageSettings:
    return SupabaseStorageSettings(
        SUPABASE_URL=os.getenv("SUPABASE_URL", "").strip() or None,
        SUPABASE_SERVICE_ROLE_KEY=(
            os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip() or None
        ),
        SUPABASE_STORAGE_BUCKET=(
            os.getenv("SUPABASE_STORAGE_BUCKET", "").strip() or "uploads"
        ),
    )


def get_email_settings() -> EmailSettings:
    port = os.getenv("SMTP_PORT", "").strip()
    smtp_host = os.getenv("SMTP_HOST", "").strip() or None
    resend_api_key = os.getenv("RESEND_API_KEY", "").strip() or None
    use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower()
    try:
        smtp_port = int(port) if port else 587
    except ValueError as error:
        if smtp_host and not resend_api_key:
            raise ValueError("SMTP_PORT deve ser um número inteiro.") from error
        smtp_port = 587
    return EmailSettings(
        RESEND_API_KEY=resend_api_key,
        SMTP_HOST=smtp_host,
        SMTP_PORT=smtp_port,
        SMTP_USERNAME=os.getenv("SMTP_USERNAME", "").strip() or None,
        SMTP_PASSWORD=os.getenv("SMTP_PASSWORD", "") or None,
        SMTP_USE_TLS=use_tls not in {"0", "false", "no", "off"},
        EMAIL_FROM=os.getenv("EMAIL_FROM", "").strip() or None,
        ADMIN_EMAIL=os.getenv("ADMIN_EMAIL", "").strip() or None,
        LOJISTA_EMAIL=os.getenv("LOJISTA_EMAIL", "").strip() or None,
    )


def get_store_brand_settings() -> StoreBrandSettings:
    return StoreBrandSettings(
        STORE_LOGO_URL=os.getenv("STORE_LOGO_URL", "").strip() or None,
        STORE_NAME=os.getenv("STORE_NAME", "").strip() or "WM Imports",
    )


def _origin(value: str) -> str:
    value = value.strip()
    parsed = urlsplit(value)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return value.rstrip("/")


def get_cors_origins() -> list[str]:
    configured = [
        os.getenv("FRONTEND_URL", ""),
        *os.getenv("CORS_ORIGINS", "").split(","),
    ]
    origins = list(DEFAULT_CORS_ORIGINS)
    for value in configured:
        origin = _origin(value)
        if origin and origin not in origins:
            origins.append(origin)
    return origins
