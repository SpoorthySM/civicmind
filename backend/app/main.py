"""CivicMind AI backend."""

from fastapi import FastAPI
from sqlalchemy import text

from app.db import get_engine
from app.routers import admin, auth, city

app = FastAPI(
    title="CivicMind AI",
    version="0.1.0",
    description="Interdepartmental coordination of road works, informed by citizen reports.",
)

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(city.router)


@app.get("/health", tags=["system"])
def health() -> dict:
    with get_engine().connect() as conn:
        postgis = conn.execute(text("SELECT postgis_lib_version()")).scalar()
    return {"status": "ok", "postgis": postgis}
