import os
from urllib.parse import urlsplit


DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
)
CORS_ORIGIN_REGEX = r"https://.*\.vercel\.app"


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
