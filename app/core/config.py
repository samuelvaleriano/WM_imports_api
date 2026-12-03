from dataclasses import dataclass
import os
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SupabaseStorageSettings:
    SUPABASE_URL: str | None = None
    SUPABASE_SERVICE_ROLE_KEY: str | None = None
    SUPABASE_STORAGE_BUCKET: str = "uploads"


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
