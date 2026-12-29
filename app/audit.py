"""In-memory access log. Holds who did what and to which record, never the clinical content."""
from datetime import datetime, timezone

LOG: list[dict] = []


def record(actor: str, action: str, target: str) -> None:
    LOG.append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "actor": actor,
                "action": action, "target": target})
