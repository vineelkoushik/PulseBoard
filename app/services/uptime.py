from datetime import datetime, timedelta, timezone
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session
from app.models.monitor_result import MonitorResult
def calculate_uptime(
    db: Session,
    monitor_id: int,
    workspace_id: int,
    now: datetime | None = None,
) -> dict:
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    cutoff_24h = current_time - timedelta(hours=24)
    cutoff_7d = current_time - timedelta(days=7)
    cutoff_30d = current_time - timedelta(days=30)
    result = db.execute(
        select(
            func.count(
                case((MonitorResult.checked_at >= cutoff_24h, 1))
            ).label("total_24h"),
            func.count(
                case(
                    (
                        and_(
                            MonitorResult.checked_at >= cutoff_24h,
                            MonitorResult.is_success.is_(True),
                        ),
                        1,
                    )
                )
            ).label("success_24h"),
            func.count(
                case((MonitorResult.checked_at >= cutoff_7d, 1))
            ).label("total_7d"),
            func.count(
                case(
                    (
                        and_(
                            MonitorResult.checked_at >= cutoff_7d,
                            MonitorResult.is_success.is_(True),
                        ),
                        1,
                    )
                )
            ).label("success_7d"),
            func.count(
                case((MonitorResult.checked_at >= cutoff_30d, 1))
            ).label("total_30d"),
            func.count(
                case(
                    (
                        and_(
                            MonitorResult.checked_at >= cutoff_30d,
                            MonitorResult.is_success.is_(True),
                        ),
                        1,
                    )
                )
            ).label("success_30d"),
        ).where(
            MonitorResult.monitor_id == monitor_id,
            MonitorResult.workspace_id == workspace_id,
            MonitorResult.checked_at >= cutoff_30d,
            MonitorResult.checked_at <= current_time,
        )
    ).one()

    windows = {
        "24h": (result.total_24h, result.success_24h),
        "7d": (result.total_7d, result.success_7d),
        "30d": (result.total_30d, result.success_30d),
    }

    uptime = {}

    for window, (total, successful) in windows.items():
        failed = total - successful
        percentage = (
            round((successful / total) * 100, 2)
            if total > 0
            else None
        )

        uptime[window] = {
            "total_checks": total,
            "successful_checks": successful,
            "failed_checks": failed,
            "uptime_percentage": percentage,
        }

    return uptime
