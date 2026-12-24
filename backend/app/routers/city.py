"""Read-only city data for signed-in users: departments and the road network."""

import json
from datetime import date

from dateutil.relativedelta import relativedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import get_current_user, require_roles
from app.models import Department, RoadSegment, Role, User
from app.schemas import DepartmentOut, RoadStats

router = APIRouter(tags=["city"])
staff_only = require_roles(Role.DEPT_OFFICIAL, Role.DEPT_ADMIN, Role.SYSTEM_ADMIN)


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> list[Department]:
    return list(db.scalars(select(Department).order_by(Department.code)))


@router.get("/roads/stats", response_model=RoadStats)
def road_stats(db: Session = Depends(get_db), _: User = Depends(staff_only)) -> RoadStats:
    months = get_settings().road_moratorium_months
    today = date.today()
    cutoff = today - relativedelta(months=months)
    count, total_m, moratorium = db.execute(
        select(
            func.count(RoadSegment.id),
            func.coalesce(func.sum(RoadSegment.length_m), 0.0),
            func.count(RoadSegment.id).filter(RoadSegment.last_relaid_on > cutoff),
        )
    ).one()
    return RoadStats(segments=count, total_km=round(total_m / 1000, 2), under_moratorium=moratorium,
                     moratorium_months=months, as_of=today)


@router.get("/roads")
def roads_in_bbox(
    min_lon: float = Query(..., ge=-180, le=180), min_lat: float = Query(..., ge=-90, le=90),
    max_lon: float = Query(..., ge=-180, le=180), max_lat: float = Query(..., ge=-90, le=90),
    limit: int = Query(2000, le=10000),
    db: Session = Depends(get_db), _: User = Depends(staff_only),
) -> dict:
    """Road segments inside a bounding box, as GeoJSON for the map."""
    if min_lon >= max_lon or min_lat >= max_lat:
        raise HTTPException(status_code=422, detail="Bounding box is empty")
    envelope = func.ST_MakeEnvelope(min_lon, min_lat, max_lon, max_lat, 4326)
    rows = db.execute(
        select(RoadSegment.id, RoadSegment.name, RoadSegment.highway, RoadSegment.length_m,
               RoadSegment.last_relaid_on, func.ST_AsGeoJSON(RoadSegment.geom))
        .where(func.ST_Intersects(RoadSegment.geom, envelope))
        .limit(limit)
    ).all()
    features = [
        {
            "type": "Feature",
            "id": r[0],
            "geometry": json.loads(r[5]),
            "properties": {"name": r[1], "highway": r[2], "length_m": round(r[3], 1),
                           "last_relaid_on": r[4].isoformat() if r[4] else None},
        }
        for r in rows
    ]
    return {"type": "FeatureCollection", "features": features, "truncated": len(features) == limit}
