
from datetime import datetime
from pydantic import BaseModel, ConfigDict


class IncidentResponse(BaseModel):
    id: int
    workspace_id: int
    monitor_id: int
    started_at: datetime
    resolved_at: datetime | None
    last_error: str | None

    model_config = ConfigDict(from_attributes=True)


class IncidentListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    incidents: list[IncidentResponse]
