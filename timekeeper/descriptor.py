from __future__ import annotations
import re
from dataclasses import dataclass

TARGET_MAX = 160
DETAIL_MAX = 200
NO_RULE = "unknown"
LIVENESS_KINDS = {
    "heartbeat",
    "idle_start",
    "idle_end",
    "session_start",
    "session_end",
    "turn_end",
}
_WS = re.compile("\\s+")


def _clean(s, cap: int) -> str | None:
    if s is None:
        return None
    if not isinstance(s, str):
        s = str(s)
    s = _WS.sub(" ", s).strip()
    if not s:
        return None
    return s if len(s) <= cap else s[: cap - 1] + "…"


@dataclass
class Descriptor:
    action: str = "unknown"
    target: str | None = None
    detail: str | None = None
    paths: tuple[str, ...] = ()
    source: str = "none"
    unavailable: str | None = None
    liveness: bool = False

    @property
    def ok(self) -> bool:
        return self.unavailable is None and (not self.liveness)

    def line(self) -> str:
        if self.unavailable:
            return f"[{self.action}] (not captured: {self.unavailable})"
        bits = [self.action]
        if self.target:
            bits.append(self.target)
        if self.detail and self.detail != self.target:
            bits.append(f"— {self.detail}")
        return " ".join(bits)

    def as_dict(self) -> dict:
        d = {"action": self.action, "source": self.source}
        if self.target:
            d["target"] = self.target
        if self.detail:
            d["detail"] = self.detail
        if self.paths:
            d["paths"] = list(self.paths)
        if self.unavailable:
            d["unavailable"] = self.unavailable
        return d


def describe(ev):
    kind = ev.kind
    meta = ev.meta
    if kind == "front":
        return Descriptor(action="matched project", target=ev.client, source="poller")
    if kind in ("note", "start", "stop", "add", "tag", "retag", "billable"):
        note = _clean(meta.get("note"), TARGET_MAX)
        if not note and kind in ("start", "stop", "tag"):
            return Descriptor(action=kind, source="manual", liveness=True)
        return Descriptor(
            action=kind, target=note, detail=_clean(ev.tag, DETAIL_MAX), source="manual"
        )
    if kind in LIVENESS_KINDS:
        return Descriptor(action=kind, source=ev.src or "poller", liveness=True)
    return Descriptor(
        action=kind or "unknown", source=ev.src or "none", unavailable=NO_RULE
    )


def coverage(events) -> dict:
    total = described = 0
    reasons: dict[str, int] = {}
    for ev in events:
        d = describe(ev)
        if d.liveness:
            continue
        total += 1
        if d.ok:
            described += 1
        else:
            reasons[d.unavailable or "unknown"] = (
                reasons.get(d.unavailable or "unknown", 0) + 1
            )
    return {
        "describable_events": total,
        "described": described,
        "undescribed": total - described,
        "pct": round(100.0 * described / total, 1) if total else 0.0,
        "reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
    }
