"""Vercel FastAPI entry point for the dedicated online demo."""
import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from src.app.server import create_app
from src.infrastructure.database.postgres import make_postgres_engine


def build_app():
    origin = os.environ.get("CAREER_PUBLIC_ORIGIN")
    if not origin and os.environ.get("VERCEL_URL"):
        origin = "https://" + os.environ["VERCEL_URL"]
    encoded_key = os.environ.get("CAREER_SIGNING_KEY")
    database_url = os.environ.get("DATABASE_URL")
    if origin and encoded_key and database_url:
        return create_app(
            None, 0, public_origin=origin, signing_key=bytes.fromhex(encoded_key),
            online_engine=make_postgres_engine(database_url),
        )

    # Build/preview environments can import the entry point without production secrets.
    unavailable = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @unavailable.api_route("/{path:path}", methods=["GET", "POST", "PATCH"])
    def unconfigured(path: str):
        return JSONResponse({"status": "unavailable"}, status_code=503, headers={"Cache-Control": "no-store"})

    return unavailable


app = build_app()
