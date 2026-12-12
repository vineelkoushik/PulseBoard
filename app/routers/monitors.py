from fastapi import APIRouter, Depends, HTTPException, Query, status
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
from app.models.monitor_result import MonitorResult
from app.models.workspace import Workspace
from app.schemas.monitor import (
    MonitorCreate,
    MonitorUpdate,
    MonitorResponse,
)
from app.schemas.monitor_result import MonitorHistoryResponse
from app.schemas.monitor_analytics import MonitorUptimeResponse
from app.schemas.monitor_analytics import MonitorResponseTimeResponse
from app.celery_tasks import run_check
from app.services.status_cache import invalidate_status_cache
from app.services.url_security import (
    UnsafeURLError,
    validate_monitor_url,
)

router = APIRouter(prefix="/monitors", tags=["Monitors"])

PLAN_LIMITS = {
    "free": {"max_monitors": 3, "min_interval": 60},
    "pro": {"max_monitors": 20, "min_interval": 30},
}


def validate_url_or_raise(url: str) -> None:
    try:
        validate_monitor_url(url)
    except UnsafeURLError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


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
    monitor_url = str(data.url)
    validate_url_or_raise(monitor_url)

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
    monitor_data["url"] = monitor_url

    monitor = Monitor(
        workspace_id=workspace.id,
        **monitor_data,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)

    if monitor.is_public:
        invalidate_status_cache(workspace.slug)

    return monitor


@router.post(
    "/{monitor_id}/check-now",
    status_code=status.HTTP_202_ACCEPTED,
)
def check_monitor_now(
    monitor_id: int,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    monitor = get_monitor(monitor_id, workspace.id, db)
    task = run_check.delay(monitor.id)

    return {
        "message": "Monitor check queued successfully",
        "monitor_id": monitor.id,
        "task_id": task.id,
    }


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


@router.get("/{monitor_id}/history", response_model=MonitorHistoryResponse)
def get_monitor_history(
    monitor_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    monitor = get_monitor(monitor_id, workspace.id, db)
    total = db.scalar(
        select(func.count(MonitorResult.id)).where(
            MonitorResult.monitor_id == monitor.id
        )
    ) or 0
    results = db.scalars(
        select(MonitorResult)
        .where(MonitorResult.monitor_id == monitor.id)
        .order_by(MonitorResult.checked_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return MonitorHistoryResponse(
        monitor_id=monitor.id,
        total=total,
        limit=limit,
        offset=offset,
        results=results,
    )


@router.get(
    "/{monitor_id}/analytics/uptime",
    response_model=MonitorUptimeResponse,
)
def get_monitor_uptime(
    monitor_id: int,
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    monitor = get_monitor(monitor_id, workspace.id, db)
    total_checks = db.scalar(
        select(func.count(MonitorResult.id)).where(
            MonitorResult.monitor_id == monitor.id
        )
    ) or 0
    successful_checks = db.scalar(
        select(func.count(MonitorResult.id)).where(
            MonitorResult.monitor_id == monitor.id,
            MonitorResult.is_success.is_(True),
        )
    ) or 0
    failed_checks = total_checks - successful_checks
    uptime_percentage = (
        round((successful_checks / total_checks) * 100, 2)
        if total_checks > 0
        else None
    )
    return MonitorUptimeResponse(
        monitor_id=monitor.id,
        total_checks=total_checks,
        successful_checks=successful_checks,
        failed_checks=failed_checks,
        uptime_percentage=uptime_percentage,
    )


@router.get(
    "/{monitor_id}/analytics/response-time",
    response_model=MonitorResponseTimeResponse,
)
def get_monitor_response_time(
    monitor_id: int,
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    monitor = get_monitor(monitor_id, workspace.id, db)
    stats = db.execute(
        select(
            func.count(MonitorResult.id),
            func.count(MonitorResult.response_time_ms),
            func.avg(MonitorResult.response_time_ms),
            func.min(MonitorResult.response_time_ms),
            func.max(MonitorResult.response_time_ms),
        ).where(MonitorResult.monitor_id == monitor.id)
    ).one()

    total_checks, response_time_samples, average, minimum, maximum = stats

    return MonitorResponseTimeResponse(
        monitor_id=monitor.id,
        total_checks=total_checks,
        response_time_samples=response_time_samples,
        average_response_time_ms=(
            round(float(average), 2) if average is not None else None
        ),
        min_response_time_ms=minimum,
        max_response_time_ms=maximum,
    )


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
    was_public = monitor.is_public

    updates = data.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields provided for update",
        )
    if "url" in updates and updates["url"] is not None:
        updates["url"] = str(updates["url"])
        validate_url_or_raise(updates["url"])

    limits = PLAN_LIMITS.get(workspace.plan, PLAN_LIMITS["free"])
    interval = updates.get("interval_seconds", monitor.interval_seconds)
    if interval < limits["min_interval"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Minimum interval for {workspace.plan} plan is {limits['min_interval']} seconds",
        )

    for field, value in updates.items():
        setattr(monitor, field, value)

    db.commit()
    db.refresh(monitor)

    if was_public or monitor.is_public:
        invalidate_status_cache(workspace.slug)

    return monitor


@router.delete("/{monitor_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_monitor(
    monitor_id: int,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    monitor = get_monitor(monitor_id, workspace.id, db)
    was_public = monitor.is_public

    db.delete(monitor)
    db.commit()

    if was_public:
        invalidate_status_cache(workspace.slug)
