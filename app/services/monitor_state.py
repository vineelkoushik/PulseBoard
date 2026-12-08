from app.models.monitor import Monitor
def update_monitor_state(monitor: Monitor, is_success: bool) -> None:
    if is_success:
        monitor.state = "up"
        monitor.consecutive_failures = 0
    else:
        monitor.state = "down"
        monitor.consecutive_failures += 1