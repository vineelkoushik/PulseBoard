from datetime import datetime, timezone
from html import escape
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.schemas.public_status import PublicStatusResponse
from app.services.uptime import calculate_uptime
from app.services.status_cache import (
    get_cached_status,
    set_cached_status,
)
router = APIRouter(prefix="/status", tags=["Public Status"])
def build_public_status(slug: str, db: Session) -> dict:
    cached_data = get_cached_status(slug)
    if cached_data is not None:
        return cached_data
    workspace = db.scalar(
        select(Workspace).where(Workspace.slug == slug)
    )
    if workspace is None:
        raise HTTPException(
            status_code=404,
            detail="Public status page not found",
        )
    monitors = db.scalars(
        select(Monitor).where(
            Monitor.workspace_id == workspace.id,
            Monitor.is_public.is_(True),
        ).order_by(Monitor.id)
    ).all()
    monitor_statuses = []
    for monitor in monitors:
        uptime = calculate_uptime(
            db=db,
            monitor_id=monitor.id,
            workspace_id=workspace.id,
        )
        monitor_statuses.append({
            "monitor_id": monitor.id,
            "name": monitor.name,
            "state": monitor.state,
            "uptime_24h": uptime["24h"],
            "uptime_7d": uptime["7d"],
            "uptime_30d": uptime["30d"],
        })
    states = [monitor["state"] for monitor in monitor_statuses]
    if not states or any(state not in {"up", "down"} for state in states):
        overall_status = "unknown"
    elif all(state == "up" for state in states):
        overall_status = "operational"
    elif all(state == "down" for state in states):
        overall_status = "major_outage"
    elif any(state == "down" for state in states):
        overall_status = "partial_outage"
    else:
        overall_status = "unknown"
    response = PublicStatusResponse(
        workspace_name=workspace.name,
        workspace_slug=workspace.slug,
        overall_status=overall_status,
        generated_at=datetime.now(timezone.utc),
        monitors=monitor_statuses,
    )
    payload = response.model_dump(mode="json")
    set_cached_status(slug, payload)
    return payload
@router.get("/{slug}/json", response_model=PublicStatusResponse)
def public_status_json(
    slug: str,
    db: Session = Depends(get_db),
):
    return build_public_status(slug, db)
@router.get("/{slug}", response_class=HTMLResponse)
def public_status_html(
    slug: str,
    db: Session = Depends(get_db),
):
    data = build_public_status(slug, db)
    monitor_rows = ""
    for monitor in data["monitors"]:
        monitor_rows += f"""
        <tr>
            <td>{escape(monitor["name"])}</td>
            <td>{escape(monitor["state"].upper())}</td>
            <td>{monitor["uptime_24h"]["uptime_percentage"]}%</td>
            <td>{monitor["uptime_7d"]["uptime_percentage"]}%</td>
            <td>{monitor["uptime_30d"]["uptime_percentage"]}%</td>
        </tr>
        """
    if not monitor_rows:
        monitor_rows = """
        <tr>
            <td colspan="5">No public monitors available.</td>
        </tr>
        """
    page = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>{escape(data["workspace_name"])} - Public Status</title>
        <style>
            body {{ font-family: Arial, sans-serif; max-width: 900px;
                   margin: 40px auto; padding: 0 20px; }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 20px; }}
            th, td {{ padding: 12px; border: 1px solid #ddd; text-align: left; }}
            th {{ background: #f2f2f2; }}
        </style>
    </head>
    <body>
        <h1>{escape(data["workspace_name"])}</h1>
        <h2>Overall status: {escape(data["overall_status"].replace("_", " ").upper())}</h2>
        <p>Last updated: {escape(data["generated_at"])}</p>
        <h2>Public Monitors</h2>
        <table>
            <thead>
                <tr>
                    <th>Monitor</th>
                    <th>State</th>
                    <th>24-hour uptime</th>
                    <th>7-day uptime</th>
                    <th>30-day uptime</th>
                </tr>
            </thead>
            <tbody>
                {monitor_rows}
            </tbody>
        </table>
    </body>
    </html>
    """

    return HTMLResponse(content=page)
