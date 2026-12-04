"""A tiny stand-in for the Temporal orchestration system.

It keeps the shape of a Temporal workflow: named activities run in order, each with retries for
transient errors, and every attempt is recorded in the workflow's history. There is no server,
persistence or worker pool; activities just run in this process.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable


class Transient(Exception):
    """An error worth retrying, such as a dropped NETCONF session."""


class ActivityFailed(Exception):
    def __init__(self, workflow: str, activity: str, cause: Exception):
        self.activity = activity
        super().__init__(f"{workflow}: {activity} failed: {cause}")


@dataclass
class Workflow:
    name: str
    log: Callable[[str], None] = print
    history: list[dict] = field(default_factory=list)

    def activity(self, name: str, fn: Callable[..., Any], *args, retries: int = 2) -> Any:
        for attempt in range(1, retries + 2):
            started = datetime.now(timezone.utc)
            try:
                result = fn(*args)
            except Transient as e:
                self._record(name, attempt, started, f"retry: {e}")
                if attempt <= retries:
                    continue
                raise ActivityFailed(self.name, name, e) from e
            except Exception as e:
                self._record(name, attempt, started, f"failed: {e}")
                raise ActivityFailed(self.name, name, e) from e
            self._record(name, attempt, started, "ok")
            return result

    def _record(self, activity: str, attempt: int, started: datetime, status: str) -> None:
        self.history.append({"activity": activity, "attempt": attempt, "started": started.isoformat(), "status": status})
        self.log(f"[{self.name}] {activity}: {status}")
