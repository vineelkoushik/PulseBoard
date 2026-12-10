
from datetime import datetime
from pydantic import BaseModel


class PublicUptimeWindow(BaseModel):
    total_checks: int
    successful_checks: int
    failed_checks: int
    uptime_percentage: float | None


class PublicMonitorStatus(BaseModel):
    monitor_id: int
    name: str
    state: str
    uptime_24h: PublicUptimeWindow
    uptime_7d: PublicUptimeWindow
    uptime_30d: PublicUptimeWindow


class PublicIncident(BaseModel):
    monitor_name: str
    started_at: datetime
    resolved_at: datetime | None


class PublicStatusResponse(BaseModel):
    workspace_name: str
    workspace_slug: str
    overall_status: str
    generated_at: datetime
    monitors: list[PublicMonitorStatus]
    incidents: list[PublicIncident]
