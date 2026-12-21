"""Live-connection registry for patient<->supporter chat.

Maps each grant thread to the patient-side and supporter-side WebSocket
connections currently open (multi-tab/multi-device supported).

Single-process only: this assumes one backend instance (true for the
current Railway deployment). Multi-instance fan-out would need a shared
pub/sub (e.g. Redis) — deliberately out of scope for v1.
"""


class SupporterRegistry:
    def __init__(self):
        # grant_id -> {"patient": set[ws], "supporter": set[ws]}
        self._conns = {}

    def _bucket(self, grant_id: int) -> dict:
        return self._conns.setdefault(grant_id, {"patient": set(), "supporter": set()})

    def register(self, grant_id: int, role: str, ws) -> bool:
        """Add a connection. Returns True if this is the role's first live conn."""
        bucket = self._bucket(grant_id)
        first = len(bucket[role]) == 0
        bucket[role].add(ws)
        return first

    def unregister(self, grant_id: int, role: str, ws) -> bool:
        """Remove a connection. Returns True if it was the role's last live conn."""
        bucket = self._conns.get(grant_id)
        if not bucket:
            return False
        bucket[role].discard(ws)
        last = len(bucket[role]) == 0
        if not bucket["patient"] and not bucket["supporter"]:
            del self._conns[grant_id]
        return last

    def is_online(self, grant_id: int, role: str) -> bool:
        bucket = self._conns.get(grant_id)
        return bool(bucket and bucket[role])

    def peers(self, grant_id: int, role: str) -> list:
        bucket = self._conns.get(grant_id)
        if not bucket:
            return []
        return list(bucket[role])

    async def send_to(self, grant_id: int, role: str, payload: dict) -> None:
        """Best-effort send to all live connections of one side; dead
        connections are dropped from the registry."""
        for ws in self.peers(grant_id, role):
            try:
                await ws.send_json(payload)
            except Exception:
                self.unregister(grant_id, role, ws)


supporter_registry = SupporterRegistry()
