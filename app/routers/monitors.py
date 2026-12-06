from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.database import get_db
from app.deps import (
    get_current_membership,
    get_current_workspace,
    require_admin,
)
from app.models.membership import Membership
from app.models.monitor import Monitor
from app.models.workspace import Workspace
from app.schemas.monitor import (
    MonitorCreate,
    MonitorUpdate,
    MonitorResponse,
)
router = APIRouter(prefix="/monitors", tags=["Monitors"])
PLAN_LIMITS = {
    "free": {"max_monitors": 3, "min_interval": 60},
    "pro": {"max_monitors": 20, "min_interval": 30},
}
def get_monitor(monitor_id: int, workspace_id: int, db: Session) -> Monitor:
    monitor = db.scalar(
        select(Monitor).where(
            Monitor.id == monitor_id,
            Monitor.workspace_id == workspace_id,
        )
    )
    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found",
        )
    return monitor
@router.post(
    "",
    response_model=MonitorResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_monitor(
    data: MonitorCreate,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    limits = PLAN_LIMITS.get(workspace.plan, PLAN_LIMITS["free"])
    monitor_count = db.scalar(
        select(func.count())
        .select_from(Monitor)
        .where(Monitor.workspace_id == workspace.id)
    )
    if monitor_count >= limits["max_monitors"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Monitor limit reached for your plan",
        )
    if data.interval_seconds < limits["min_interval"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Minimum interval for {workspace.plan} plan is {limits['min_interval']} seconds",
        )
    monitor_data = data.model_dump()
    monitor_data["url"] = str(data.url)
    monitor = Monitor(
        workspace_id=workspace.id,
        **monitor_data,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)
    return monitor
@router.get("", response_model=list[MonitorResponse])
def list_monitors(
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(Monitor)
        .where(Monitor.workspace_id == workspace.id)
        .order_by(Monitor.id.desc())
    ).all()
@router.get("/{monitor_id}", response_model=MonitorResponse)
def get_monitor_by_id(
    monitor_id: int,
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    return get_monitor(monitor_id, workspace.id, db)
@router.patch("/{monitor_id}", response_model=MonitorResponse)
def update_monitor(
    monitor_id: int,
    data: MonitorUpdate,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    monitor = get_monitor(monitor_id, workspace.id, db)
    updates = data.model_dump(exclude_unset=True)

    if not updates:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields provided for update",
        )

    limits = PLAN_LIMITS.get(workspace.plan, PLAN_LIMITS["free"])
    interval = updates.get("interval_seconds", monitor.interval_seconds)

    if interval < limits["min_interval"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Minimum interval for {workspace.plan} plan is {limits['min_interval']} seconds",
        )
    if "url" in updates and updates["url"] is not None:
        updates["url"] = str(updates["url"])
    for field, value in updates.items():
        setattr(monitor, field, value)
    db.commit()
    db.refresh(monitor)
    return monitor
@router.delete("/{monitor_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_monitor(
    monitor_id: int,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    monitor = get_monitor(monitor_id, workspace.id, db)
    db.delete(monitor)
    db.commit()
