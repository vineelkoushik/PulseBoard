
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_membership, get_current_workspace
from app.models.incident import Incident
from app.models.membership import Membership
from app.models.workspace import Workspace
from app.schemas.incident import IncidentListResponse, IncidentResponse

router = APIRouter(prefix="/incidents", tags=["Incidents"])


@router.get("", response_model=IncidentListResponse)
def list_incidents(
    incident_status: Literal["open", "resolved"] | None = Query(
        default=None,
        alias="status",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    query = select(Incident).where(
        Incident.workspace_id == workspace.id
    )

    if incident_status == "open":
        query = query.where(Incident.resolved_at.is_(None))
    elif incident_status == "resolved":
        query = query.where(Incident.resolved_at.is_not(None))

    total = db.scalar(
        select(func.count()).select_from(query.subquery())
    ) or 0

    incidents = db.scalars(
        query
        .order_by(Incident.started_at.desc(), Incident.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    return IncidentListResponse(
        total=total,
        limit=limit,
        offset=offset,
        incidents=incidents,
    )


@router.get("/{incident_id}", response_model=IncidentResponse)
def get_incident(
    incident_id: int,
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    incident = db.scalar(
        select(Incident).where(
            Incident.id == incident_id,
            Incident.workspace_id == workspace.id,
        )
    )

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found",
        )

    return incident
