
from datetime import datetime
from pydantic import BaseModel, ConfigDict

class MonitorResultResponse(BaseModel):
    id: int
    monitor_id: int
    checked_at: datetime
    status_code: int | None
    response_time_ms: int | None
    is_success: bool
    error_message: str | None

    model_config = ConfigDict(from_attributes=True)

class MonitorHistoryResponse(BaseModel):
    monitor_id: int
    total: int
    limit: int
    offset: int
    results: list[MonitorResultResponse]
