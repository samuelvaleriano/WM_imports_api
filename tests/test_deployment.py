import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.core.config import (
    CORS_ORIGIN_REGEX,
    DEFAULT_CORS_ORIGINS,
    get_cors_origins,
)


class DeploymentTests(unittest.TestCase):
    def test_cors_origins_include_environment_urls_and_localhost(self):
        with patch.dict(
            os.environ,
            {
                "FRONTEND_URL": "https://store.example.com/path",
                "CORS_ORIGINS": (
                    "https://admin.example.com, "
                    "https://store.example.com/another-path"
                ),
            },
        ):
            origins = get_cors_origins()

        self.assertEqual(origins[: len(DEFAULT_CORS_ORIGINS)], list(DEFAULT_CORS_ORIGINS))
        self.assertIn("https://store.example.com", origins)
        self.assertIn("https://admin.example.com", origins)
        self.assertEqual(origins.count("https://store.example.com"), 1)
        self.assertEqual(CORS_ORIGIN_REGEX, r"https://.*\.vercel\.app")

    def test_health_endpoint_returns_ok(self):
        app = FastAPI()
        app.include_router(health_router)
        with TestClient(app) as client:
            response = client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_vercel_subdomain_origin_passes_cors(self):
        app = FastAPI()
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173"],
            allow_origin_regex=CORS_ORIGIN_REGEX,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        app.include_router(health_router)

        with TestClient(app) as client:
            response = client.options(
                "/health",
                headers={
                    "Origin": "https://preview-branch.vercel.app",
                    "Access-Control-Request-Method": "GET",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"],
            "https://preview-branch.vercel.app",
        )


if __name__ == "__main__":
    unittest.main()
