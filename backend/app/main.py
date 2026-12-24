"""CivicMind AI backend."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from sqlalchemy import text

from app.db import get_engine
from app.routers import admin, auth, city, coordination

app = FastAPI(
    title="CivicMind AI",
    version="0.1.0",
    description="Interdepartmental coordination of road works, informed by citizen reports.",
)

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(city.router)
app.include_router(coordination.router)


@app.get("/health", tags=["system"])
def health() -> dict:
    with get_engine().connect() as conn:
        postgis = conn.execute(text("SELECT postgis_lib_version()")).scalar()
    return {"status": "ok", "postgis": postgis}


@app.get("/console", include_in_schema=False)
def console() -> FileResponse:
    """The coordination console: sign in, review recommendations on the map, approve or reject."""
    return FileResponse(Path(__file__).parent / "static" / "console.html", media_type="text/html")
