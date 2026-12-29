from __future__ import annotations
import bisect
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from .config import UNASSIGNED, Config, project_label, title_is_a_topic_label
from .events import Event

MEETING, MANUAL, INFERRED = ("meeting", "manual", "inferred")
_PRECEDENCE = {MEETING: 3, MANUAL: 2, INFERRED: 1}
ATTENDED, AGENT_ONLY, CONTESTED = ("attended", "agent_only", "contested")


@dataclass
class Claim:
    client: str
    start: datetime
    end: datetime
    kind: str
    session: str | None = None
    tag: str | None = None
    anchor: datetime | None = None
    offline: bool = False
    bridged: bool = False
    label: str | None = None

    @property
    def seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())


@dataclass
class Span:
    client: str
    start: datetime
    end: datetime
    kind: str
    klass: str
    tag: str = "unspecified"
    candidates: tuple[str, ...] = ()
    billable: bool = True
    correction: str | None = None

    @property
    def minutes(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds()) / 60.0


@dataclass
class Result:
    spans: list[Span] = field(default_factory=list)
    unattributed_minutes: float = 0.0
    unattributed_by_label: dict[str, float] = field(default_factory=dict)
    label_minutes: dict[str, dict[str, float]] = field(default_factory=dict)
    skipped_lines: int = 0
    flags: list[dict] = field(default_factory=list)

    def by_client(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for s in self.spans:
            b = out.setdefault(
                s.client, {ATTENDED: 0.0, AGENT_ONLY: 0.0, CONTESTED: 0.0}
            )
            b[s.klass] = b.get(s.klass, 0.0) + s.minutes
        return out

    def by_tag(self, client: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for s in self.spans:
            if s.client == client and s.klass != CONTESTED:
                out[s.tag] = out.get(s.tag, 0.0) + s.minutes
        return out

    def by_label(self, client: str) -> dict[str, float]:
        return dict(
            sorted(self.label_minutes.get(client, {}).items(), key=lambda kv: -kv[1])
        )


def resolve_client(ev: Event, cfg: Config) -> tuple[str | None, str]:
    if ev.client:
        return (ev.client, "tagged")
    if ev.src == "poller" and ev.kind == "front":
        if title_is_a_topic_label(ev.app, ev.title):
            hit = cfg.client_for_text(ev.app)
        else:
            hit = cfg.client_for_text(ev.title) or cfg.client_for_text(ev.app)
        if hit:
            return (hit, "window")
    if ev.cwd:
        hit = cfg.client_for_path(ev.cwd)
        if hit:
            return (hit, "cwd")
    d = ev.descriptor
    if d.ok:
        for p in d.paths:
            hit = cfg.client_for_path(p)
            if hit:
                return (hit, "descriptor_path")
        hit = cfg.client_for_text(" ".join((x for x in (d.target, d.detail) if x)))
        if hit:
            return (hit, "descriptor_text")
    return (None, "none")


def _resolve_client(ev: Event, cfg: Config) -> str | None:
    return resolve_client(ev, cfg)[0]


def _idle_spans(events: list[Event], gap: timedelta) -> list[tuple[datetime, datetime]]:
    spans: list[tuple[datetime, datetime]] = []
    open_start: datetime | None = None
    last_beat: datetime | None = None
    for ev in events:
        if ev.kind == "idle_start":
            open_start = ev.t
        elif ev.kind == "idle_end" and open_start:
            spans.append((open_start, ev.t))
            open_start = None
        if ev.kind in ("heartbeat", "front"):
            if last_beat and ev.t - last_beat > gap:
                spans.append((last_beat, ev.t))
            last_beat = ev.t
    return spans


def _overlaps(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> bool:
    return a0 < b1 and b0 < a1


def _build_inferred(
    events: list[Event], cfg: Config, idle_gap: timedelta
) -> tuple[list[Claim], list[dict]]:
    anchors: dict[str, list[tuple[datetime, str, str | None, str | None]]] = {}
    session_end: dict[str, datetime] = {}
    for ev in events:
        if ev.src == "manual" or ev.src in ("calendar", "otter"):
            continue
        client = _resolve_client(ev, cfg)
        if ev.kind == "session_end" and ev.session:
            session_end[ev.session] = ev.t
        if not ev.is_human:
            continue
        if not client:
            if ev.src != "claude_hook" or not ev.cwd:
                continue
            client = UNASSIGNED
        key = ev.session or f"front:{client}"
        if ev.cwd:
            label = project_label(ev.cwd)
        else:
            label = ev.title or ev.app or None
            if label and len(label) > 60:
                label = label[:59] + "…"
        anchors.setdefault(key, []).append((ev.t, client, ev.tag, label))
    claims: list[Claim] = []
    pending_bridges: list[tuple[Claim, datetime, str]] = []
    for key, items in anchors.items():
        items.sort(key=lambda it: (it[0], it[1]))
        for i, (t, client, tag, label) in enumerate(items):
            nxt = items[i + 1][0] if i + 1 < len(items) else None
            hard_stop = session_end.get(key)
            tail = t + idle_gap
            if hard_stop and hard_stop > t:
                tail = min(tail, hard_stop)
            if nxt and nxt <= tail:
                end = nxt
            else:
                end = tail
            c = Claim(
                client=client,
                start=t,
                end=end,
                kind=INFERRED,
                session=key,
                tag=tag,
                anchor=t,
                label=label,
            )
            claims.append(c)
            if nxt and nxt > tail and (items[i + 1][1] == client):
                pending_bridges.append((c, nxt, client))
    flags: list[dict] = []
    if cfg.params.get("bridge_on_return", True):
        for claim, resume_at, client in pending_bridges:
            interior_start, interior_end = (claim.end, resume_at)
            blocked = any(
                (
                    o.client != client
                    and _overlaps(interior_start, interior_end, o.start, o.end)
                    for o in claims
                )
            )
            if blocked:
                flags.append(
                    {
                        "type": "bridge_blocked",
                        "client": client,
                        "from": interior_start.isoformat(),
                        "to": interior_end.isoformat(),
                        "detail": "same session resumed but another client held the interval",
                    }
                )
            else:
                claim.end = resume_at
                claim.bridged = True
    return (claims, flags)


def _build_manual(
    events: list[Event], cfg: Config, idle_gap: timedelta, window_end: datetime
) -> list[Claim]:
    claims: list[Claim] = []
    open_claim: Claim | None = None
    for ev in events:
        if ev.src != "manual":
            continue
        if ev.kind == "add" and ev.client and ev.start and ev.end:
            claims.append(
                Claim(
                    client=ev.client,
                    start=ev.start,
                    end=ev.end,
                    kind=MANUAL,
                    tag=ev.tag,
                    anchor=ev.start,
                    label=ev.meta.get("note") or ev.tag,
                    offline=bool(ev.meta.get("offline")),
                )
            )
            continue
        if ev.kind == "start" and ev.client:
            if open_claim:
                open_claim.end = ev.t
            open_claim = Claim(
                client=ev.client,
                start=ev.t,
                end=window_end,
                kind=MANUAL,
                tag=ev.tag,
                anchor=ev.t,
                label=ev.meta.get("note") or ev.tag,
                offline=bool(ev.meta.get("offline")),
            )
            claims.append(open_claim)
        elif ev.kind == "stop" and open_claim:
            open_claim.end = ev.t
            open_claim = None
        elif ev.kind == "tag" and open_claim and ev.tag:
            open_claim.tag = ev.tag
    idle = _idle_spans(events, timedelta(minutes=cfg.params.get("sleep_gap_min", 2)))
    trimmed: list[Claim] = []
    for c in claims:
        if c.offline:
            trimmed.append(c)
            continue
        cur = c
        for i0, i1 in idle:
            if not _overlaps(cur.start, cur.end, i0, i1):
                continue
            if i1 - i0 > idle_gap and i0 + idle_gap < cur.end:
                cur = Claim(**{**cur.__dict__, "end": max(cur.start, i0 + idle_gap)})
        trimmed.append(cur)
    return [c for c in trimmed if c.seconds > 0]


_ACCEPTED_RESPONSES = ("accepted", "organizer", "owner")
_PLANNED_BLOCK_PREFIX = "Work: "


def _meeting_response(ev: Event) -> str:
    return str(ev.meta.get("my_response") or ev.meta.get("response") or "").casefold()


def _build_meetings(events: list[Event], cfg: Config) -> list[Claim]:
    by_id: dict[str, Claim] = {}
    latest: dict[str, str] = {}
    for ev in events:
        if ev.src == "calendar" and ev.meta.get("event_id"):
            latest[ev.meta["event_id"]] = _meeting_response(ev)
    for ev in events:
        if ev.src not in ("calendar", "otter") or not (
            ev.start and ev.end and ev.client
        ):
            continue
        if ev.src == "calendar":
            if str(ev.meta.get("summary") or "").startswith(_PLANNED_BLOCK_PREFIX):
                continue
            resp = latest.get(ev.meta.get("event_id"), _meeting_response(ev))
            if resp not in _ACCEPTED_RESPONSES:
                continue
        key = ev.meta.get("event_id") or f"{ev.client}:{ev.start.isoformat()}"
        title = ev.title or ev.meta.get("title") or ev.meta.get("summary")
        claim = Claim(
            client=ev.client,
            start=ev.start,
            end=ev.end,
            kind=MEETING,
            tag=ev.tag or "meeting",
            anchor=ev.start,
            label=title or "meeting",
        )
        if ev.src == "otter" or key not in by_id:
            by_id[key] = claim
    return list(by_id.values())


def _apply_corrections(result: "Result", events: list[Event]) -> None:
    for ev in events:
        if ev.kind not in ("retag", "billable") or not ev.client:
            continue
        w0, w1 = (ev.start, ev.end)
        if not w0 or not w1:
            continue
        for sp in result.spans:
            if sp.client != ev.client:
                continue
            if sp.end <= w0 or sp.start >= w1:
                continue
            meta = ev.meta or {}
            if ev.kind == "retag" and ev.tag:
                sp.tag = ev.tag
            elif ev.kind == "billable":
                sp.billable = bool(meta.get("billable", True))
            if meta.get("reason"):
                sp.correction = str(meta["reason"])


def attribute(
    events: list[Event],
    cfg: Config,
    start: datetime,
    end: datetime,
    skipped: int = 0,
    now: datetime | None = None,
    clamp_meetings: bool = False,
) -> Result:
    p = cfg.params
    idle_gap = timedelta(minutes=p.get("idle_gap_min", 15))
    slice_s = int(p.get("slice_seconds", 60))
    recency = timedelta(minutes=p.get("attention_recency_min", 30))
    hid_threshold = p.get("hid_idle_threshold_s", 300)
    horizon = min(end, now or datetime.now().astimezone())
    inferred, flags = _build_inferred(events, cfg, idle_gap)
    claims = (
        _build_meetings(events, cfg)
        + _build_manual(events, cfg, idle_gap, end)
        + inferred
    )
    for c in claims:
        if c.kind != MEETING or clamp_meetings:
            c.end = min(c.end, horizon)
    claims = [c for c in claims if c.seconds > 0 and c.end > start and (c.start < end)]
    beats = [
        (ev.t, ev.meta.get("idle_s", 0))
        for ev in events
        if ev.kind == "heartbeat" and isinstance(ev.meta.get("idle_s"), (int, float))
    ]
    beats.sort(key=lambda b: b[0])
    beat_times = [b[0] for b in beats]

    def hid_active(at: datetime) -> bool | None:
        if not beats:
            return None
        i = bisect.bisect_left(beat_times, at)
        near = [beats[j] for j in (i - 1, i) if 0 <= j < len(beats)]
        best = min(near, key=lambda b: abs((b[0] - at).total_seconds()))
        if abs((best[0] - at).total_seconds()) > 180:
            return None
        return best[1] < hid_threshold

    result = Result(skipped_lines=skipped, flags=flags)
    cursor = start
    open_span: Span | None = None
    unattributed = 0.0
    unattributed_by_label: dict[str, float] = {}
    label_minutes: dict[str, dict[str, float]] = {}
    while cursor < end:
        nxt = min(cursor + timedelta(seconds=slice_s), end)
        active = [c for c in claims if c.start <= cursor < c.end]
        winner = tag = klass = label = None
        candidates: tuple[str, ...] = ()
        if active:
            top = max((_PRECEDENCE[c.kind] for c in active))
            top_claims = [c for c in active if _PRECEDENCE[c.kind] == top]
            distinct = {c.client for c in top_claims}
            candidates = tuple(sorted(distinct))
            if len(distinct) == 1 or top > _PRECEDENCE[INFERRED]:
                chosen = top_claims[0]
                if len(distinct) > 1:
                    chosen = min(
                        top_claims, key=lambda c: (cfg.priority(c.client), c.start)
                    )
                winner, tag, label = (chosen.client, chosen.tag, chosen.label)
                klass = ATTENDED
            else:
                best = None
                for c in top_claims:
                    if c.anchor and cursor - c.anchor <= recency:
                        if best is None or (
                            cfg.priority(c.client),
                            -c.anchor.timestamp(),
                        ) < (cfg.priority(best.client), -best.anchor.timestamp()):
                            best = c
                if best is not None:
                    winner, tag, label = (best.client, best.tag, best.label)
                    active_now = hid_active(cursor)
                    klass = AGENT_ONLY if active_now is False else ATTENDED
                else:
                    winner, tag, klass = (None, None, CONTESTED)
            if klass == ATTENDED and winner and (top == _PRECEDENCE[INFERRED]):
                chosen = next((c for c in top_claims if c.client == winner))
                stale = chosen.anchor is None or cursor - chosen.anchor > idle_gap
                active_now = hid_active(cursor)
                if active_now is False or (active_now is None and stale):
                    klass = AGENT_ONLY
        if winner == UNASSIGNED:
            mins = (nxt - cursor).total_seconds() / 60.0
            unattributed += mins
            key = label or "unlabelled"
            unattributed_by_label[key] = unattributed_by_label.get(key, 0.0) + mins
            winner = None
        if winner is None and klass != CONTESTED:
            if open_span:
                result.spans.append(open_span)
                open_span = None
        else:
            key = (winner or "?", klass, tag or "unspecified")
            if (
                open_span
                and (open_span.client, open_span.klass, open_span.tag) == key
                and (open_span.end == cursor)
            ):
                open_span.end = nxt
            else:
                if open_span:
                    result.spans.append(open_span)
                open_span = Span(
                    client=winner or "?",
                    start=cursor,
                    end=nxt,
                    kind=MEETING if klass != CONTESTED else INFERRED,
                    klass=klass or ATTENDED,
                    tag=tag or "unspecified",
                    candidates=candidates,
                )
            if klass != CONTESTED:
                bucket = label_minutes.setdefault(winner or "?", {})
                lk = label or "unlabelled"
                bucket[lk] = bucket.get(lk, 0.0) + (nxt - cursor).total_seconds() / 60.0
        cursor = nxt
    if open_span:
        result.spans.append(open_span)
    result.unattributed_minutes = unattributed
    result.unattributed_by_label = dict(
        sorted(unattributed_by_label.items(), key=lambda kv: -kv[1])
    )
    result.label_minutes = label_minutes
    _apply_corrections(result, events)
    contested_min = p.get("contested_flag_min", 10)
    for s in result.spans:
        if s.klass == CONTESTED and s.minutes >= contested_min:
            result.flags.append(
                {
                    "type": "contested",
                    "from": s.start.isoformat(),
                    "to": s.end.isoformat(),
                    "minutes": round(s.minutes, 1),
                    "candidates": list(s.candidates),
                }
            )
        elif (
            s.klass == AGENT_ONLY
            and cfg.agent_only_policy(s.client) == "review"
            and (s.minutes >= contested_min)
        ):
            result.flags.append(
                {
                    "type": "agent_only",
                    "client": s.client,
                    "from": s.start.isoformat(),
                    "to": s.end.isoformat(),
                    "minutes": round(s.minutes, 1),
                }
            )
    return result


def billable_minutes(result: Result, cfg: Config, client: str) -> float:
    policy = cfg.agent_only_policy(client)
    total = 0.0
    for s in result.spans:
        if s.client != client or s.klass == CONTESTED:
            continue
        if s.klass == AGENT_ONLY and policy in ("review", "never"):
            continue
        total += s.minutes
    return total
