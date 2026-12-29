from __future__ import annotations
import json
from datetime import datetime, timedelta
from pathlib import Path
from .config import STATE_DIR

HUMAN_KINDS = {"prompt", "start", "note", "add", "front", "tag"}
MACHINE_KINDS = {"tool", "turn_end", "session_start", "session_end", "heartbeat"}


def now() -> datetime:
    return datetime.now().astimezone()


def log_path(when: datetime | None = None, state_dir: Path | None = None) -> Path:
    when = when or now()
    d = state_dir or STATE_DIR
    return d / f"events-{when:%Y-%m}.jsonl"


def append(event: dict, state_dir: Path | None = None) -> None:
    try:
        event.setdefault("t", now().strftime("%Y-%m-%dT%H:%M:%S%z"))
        p = log_path(
            parse_ts(event.get("start", "")) or parse_ts(event["t"]), state_dir
        )
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, separators=(",", ":"), default=str) + "\n")
    except OSError as exc:
        raise SystemExit(f"Cannot record time: {exc}")


def parse_ts(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return None
    return dt if dt.tzinfo else dt.astimezone()


class Event:
    __slots__ = (
        "t",
        "src",
        "kind",
        "client",
        "tag",
        "session",
        "cwd",
        "app",
        "title",
        "matched",
        "start",
        "end",
        "meta",
        "raw",
        "_desc",
    )

    def __init__(self, d: dict):
        self.raw = d
        self.t = parse_ts(d.get("t", ""))
        self.src = d.get("src", "")
        self.kind = d.get("kind", "")
        self.client = d.get("client")
        self.tag = d.get("tag")
        self.session = d.get("session")
        self.cwd = d.get("cwd")
        self.app = d.get("app")
        self.title = d.get("title")
        self.matched = d.get("matched")
        self.start = parse_ts(d.get("start", "")) if d.get("start") else None
        self.end = parse_ts(d.get("end", "")) if d.get("end") else None
        self.meta = d.get("meta") or {}
        inner = d.get("raw")
        if isinstance(inner, dict):
            self.session = self.session or inner.get("session_id")
            self.cwd = self.cwd or inner.get("cwd")
        self._desc = None

    @property
    def descriptor(self):
        if self._desc is None:
            from .descriptor import describe

            self._desc = describe(self)
        return self._desc

    @property
    def is_human(self) -> bool:
        if self.kind == "front":
            return bool(self.matched)
        return self.kind in HUMAN_KINDS

    def __repr__(self) -> str:
        return f"<Event {self.t:%m-%d %H:%M:%S} {self.src}/{self.kind} {self.client or ''}>"


def open_before(end, state_dir=None):
    """Carry a manual timer across day, week and monthly file boundaries."""
    for path in sorted(
        (state_dir or STATE_DIR).glob("events-????-??.jsonl"), reverse=True
    ):
        with path.open(encoding="utf-8", errors="replace") as f:
            rows = [line for line in f if '"manual"' in line]
        for line in reversed(rows):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict) or obj.get("src") != "manual":
                continue
            ev = Event(obj)
            if not ev.t or ev.t >= end:
                continue
            if ev.kind == "stop":
                return None
            if ev.kind == "start":
                return ev
    return None


def months_between(start, end):
    # An overnight backfill may live in the previous month's file.
    cur = (start - timedelta(days=1)).date().replace(day=1)
    while cur <= end.date():
        yield cur
        cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)


def read(
    start: datetime, end: datetime, state_dir: Path | None = None
) -> tuple[list[Event], int]:
    previous = open_before(start, state_dir)
    events: list[Event] = [previous] if previous else []
    skipped = 0
    day_set: set[str] | None = None
    if end - start <= timedelta(days=8):
        day_set, d = (set(), start.date())
        while d <= end.date():
            day_set.add(d.isoformat())
            d += timedelta(days=1)
    for m in months_between(start, end):
        p = log_path(m, state_dir=state_dir)
        if not p.exists():
            continue
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if day_set is not None and '"kind":"add"' not in line:
                    i = line.find('"t":"')
                    if i >= 0 and line[i + 5 : i + 15] not in day_set:
                        continue
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    skipped += 1
                    continue
                if not isinstance(d, dict):
                    skipped += 1
                    continue
                ev = Event(d)
                if ev.kind == "add" and ev.start:
                    ev.t = ev.start
                if ev.t is None:
                    skipped += 1
                    continue
                if (
                    ev.kind == "add"
                    and ev.start
                    and ev.end
                    and (ev.start < end)
                    and (ev.end > start)
                    or start <= ev.t <= end
                ):
                    events.append(ev)
    events.sort(key=lambda e: e.t)
    return (events, skipped)
