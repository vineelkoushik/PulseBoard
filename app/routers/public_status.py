
from datetime import datetime, timezone
from html import escape
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.incident import Incident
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
        cached_data.setdefault("incidents", [])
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

    incident_rows = db.execute(
        select(
            Incident,
            Monitor.name.label("monitor_name"),
        )
        .join(
            Monitor,
            Incident.monitor_id == Monitor.id,
        )
        .where(
            Incident.workspace_id == workspace.id,
            Monitor.workspace_id == workspace.id,
            Monitor.is_public.is_(True),
        )
        .order_by(Incident.started_at.desc())
        .limit(10)
    ).all()

    incidents = [
        {
            "monitor_name": monitor_name,
            "started_at": incident.started_at,
            "resolved_at": incident.resolved_at,
        }
        for incident, monitor_name in incident_rows
    ]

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
        incidents=incidents,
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
        uptime_24h = monitor["uptime_24h"]["uptime_percentage"]
        uptime_7d = monitor["uptime_7d"]["uptime_percentage"]
        uptime_30d = monitor["uptime_30d"]["uptime_percentage"]

        monitor_rows += f"""
        <tr>
            <td>{escape(monitor["name"])}</td>
            <td>{escape(monitor["state"].upper())}</td>
            <td>{f"{uptime_24h}%" if uptime_24h is not None else "N/A"}</td>
            <td>{f"{uptime_7d}%" if uptime_7d is not None else "N/A"}</td>
            <td>{f"{uptime_30d}%" if uptime_30d is not None else "N/A"}</td>
        </tr>
        """

    if not monitor_rows:
        monitor_rows = """
        <tr>
            <td colspan="5">No public monitors available.</td>
        </tr>
        """

    incident_rows = ""

    for incident in data["incidents"]:
        started_at = escape(str(incident["started_at"]))

        resolved_at = (
            escape(str(incident["resolved_at"]))
            if incident["resolved_at"] is not None
            else "Ongoing"
        )

        incident_rows += f"""
        <tr>
            <td>{escape(incident["monitor_name"])}</td>
            <td>{started_at}</td>
            <td>{resolved_at}</td>
        </tr>
        """

    if not incident_rows:
        incident_rows = """
        <tr>
            <td colspan="3">No incidents recorded.</td>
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

        <h2>Recent Incidents</h2>
        <table>
            <thead>
                <tr>
                    <th>Monitor</th>
                    <th>Started At</th>
                    <th>Resolved At</th>
                </tr>
            </thead>
            <tbody>
                {incident_rows}
            </tbody>
        </table>
    </body>
    </html>
    """

    return HTMLResponse(content=page)
