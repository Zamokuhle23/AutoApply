from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.services.exports.csv_export import write_jobs_csv

router = APIRouter(prefix="/api/exports", tags=["exports"])


def _snapshots() -> list[str]:
    settings = get_settings()
    return sorted(
        (path.name for path in settings.exports_dir.glob("jobs-*.csv")),
        reverse=True,
    )


@router.get("/jobs.csv")
def download_jobs_csv(db: Session = Depends(get_db)) -> FileResponse:
    result = write_jobs_csv(db)
    return FileResponse(
        result["path"],
        media_type="text/csv; charset=utf-8",
        filename="jobs.csv",
    )


@router.post("/jobs")
def refresh_jobs_csv(db: Session = Depends(get_db)) -> dict:
    result = write_jobs_csv(db)
    return {"rows": result["rows"], "path": result["path"]}


@router.post("/jobs/snapshot")
def snapshot_jobs_csv(db: Session = Depends(get_db)) -> dict:
    result = write_jobs_csv(db, snapshot=True)
    return {
        "rows": result["rows"],
        "path": result["path"],
        "snapshot": result["snapshot"],
    }


@router.get("/jobs/snapshots")
def list_snapshots() -> dict:
    return {"snapshots": _snapshots()}


@router.get("/jobs/snapshots/{name}")
def download_snapshot(name: str) -> FileResponse:
    settings = get_settings()
    if name not in _snapshots():
        raise HTTPException(status_code=404, detail="Snapshot not found.")
    return FileResponse(
        settings.exports_dir / name, media_type="text/csv; charset=utf-8", filename=name
    )
