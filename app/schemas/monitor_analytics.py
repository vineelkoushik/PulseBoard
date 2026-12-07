from pydantic import BaseModel
class MonitorUptimeResponse(BaseModel):
    monitor_id: int
    total_checks: int
    successful_checks: int
    failed_checks: int
    uptime_percentage: float | None
class MonitorResponseTimeResponse(BaseModel):
    monitor_id: int
    total_checks: int
    response_time_samples: int
    average_response_time_ms: float | None
    min_response_time_ms: int | None
    max_response_time_ms: int | None