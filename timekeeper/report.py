from __future__ import annotations
import math
from datetime import date, datetime, time, timedelta
from .attribute import (
    AGENT_ONLY,
    ATTENDED,
    CONTESTED,
    Result,
    attribute,
    billable_minutes,
    resolve_client,
)
from .attribute import _build_meetings
from .config import Config
from .events import read

GREEN, AMBER, RED, NONE = ("green", "amber", "red", "none")


def week_bounds(on: date) -> tuple[date, date]:
    monday = on - timedelta(days=on.weekday())
    return (monday, monday + timedelta(days=6))


def day_bounds(d: date) -> tuple[datetime, datetime]:
    start = datetime.combine(d, time.min).astimezone()
    return (start, datetime.combine(d + timedelta(days=1), time.min).astimezone())


def range_bounds(a: date, b: date) -> tuple[datetime, datetime]:
    return (day_bounds(a)[0], day_bounds(b)[1])


def expected_by_now(cfg: Config, target_hours: float, at: datetime) -> float:
    workdays = set(cfg.workdays)
    monday, _ = week_bounds(at.date())
    total = (
        sum((1 for i in range(7) if (monday + timedelta(days=i)).weekday() in workdays))
        or 1
    )
    done = 0.0
    for i in range(7):
        d = monday + timedelta(days=i)
        if d.weekday() not in workdays:
            continue
        if d < at.date():
            done += 1
        elif d == at.date():
            frac = max(0.0, min(1.0, (at.hour * 60 + at.minute - 9 * 60) / (8 * 60)))
            done += frac
    return target_hours * (done / total)


def band(
    cfg: Config, wtd_hours: float, target: dict | None, at: datetime
) -> tuple[str, float, str]:
    if not target or not target.get("hours_per_week"):
        return (NONE, 0.0, "")
    hours = float(target["hours_per_week"])
    kind = target.get("kind", "commitment")
    if kind == "cap" and wtd_hours > hours:
        return (RED, wtd_hours - hours, f"over cap by {wtd_hours - hours:.1f}h")
    exp = expected_by_now(cfg, hours, at)
    delta = wtd_hours - exp
    ratio = wtd_hours / exp if exp > 0 else 1.0 if wtd_hours == 0 else 2.0
    b = cfg.params.get("band", {})
    lo, hi = b.get("green", [0.9, 1.1])
    if lo <= ratio <= hi:
        return (GREEN, delta, "")
    if b.get("amber_low", 0.7) <= ratio <= b.get("amber_high", 1.2):
        return (AMBER, delta, "")
    return (RED, delta, "")


def round_period(hours: float, mode: str) -> float:
    if mode == "period_total_down_0.1h":
        return math.floor(hours * 10) / 10
    if mode == "nearest_0.25h":
        return round(hours * 4) / 4
    return round(hours, 3)


def compute(
    cfg: Config,
    start: date,
    end: date,
    at: datetime | None = None,
    reassign: bool = True,
    forecast: bool = False,
) -> dict:
    a, b = range_bounds(start, end)
    events, skipped = read(a, b)
    at = at or datetime.now().astimezone()
    res = attribute(
        events, cfg, a, b, skipped=skipped, now=at, clamp_meetings=not forecast
    )
    blocks = _blocks(res, cfg, cfg.params.get("idle_gap_min", 15))
    _attach_evidence(blocks, events, cfg)
    meeting_ivals = _merge_intervals(
        [(c.start, c.end) for c in _build_meetings(events, cfg)]
    )
    _reassignment_runs(
        blocks, meeting_ivals, timedelta(minutes=cfg.params.get("idle_gap_min", 15))
    )
    moves = [mv for blk in blocks for mv in blk["moves"]]
    applied = _reassignment_deltas(moves, res, cfg) if reassign else []
    out_min: dict[str, float] = {}
    in_min: dict[str, float] = {}
    out_windows: dict[str, list[tuple[datetime, datetime]]] = {}
    in_windows: dict[str, list[tuple[datetime, datetime]]] = {}
    reassign_flags: list[dict] = []
    for ap in applied:
        out_min[ap["from"]] = out_min.get(ap["from"], 0.0) + ap["minutes"]
        in_min[ap["to"]] = in_min.get(ap["to"], 0.0) + ap["minutes"]
        out_windows.setdefault(ap["from"], []).append((ap["start"], ap["end"]))
        in_windows.setdefault(ap["to"], []).append((ap["start"], ap["end"]))
        reassign_flags.append(
            {
                "type": "reassigned",
                "from_client": ap["from"],
                "to_client": ap["to"],
                "from": ap["start"].isoformat(),
                "to": ap["end"].isoformat(),
                "minutes": ap["minutes"],
                "detail": f"{ap['minutes']:.1f} min of contiguous {cfg.display(ap['to'])} evidence inside a {cfg.display(ap['from'])} block reassigned to {cfg.display(ap['to'])}.",
            }
        )
    blocked_flags: list[dict] = []
    for blk in blocks:
        for bm in blk["blocked_meeting"]:
            blocked_flags.append(
                {
                    "type": "reassign_blocked_meeting",
                    "client": blk["client"],
                    "to_client": bm["to"],
                    "from": bm["start"].isoformat(),
                    "to": bm["end"].isoformat(),
                    "minutes": bm["minutes"],
                    "detail": f"{bm['minutes']:.1f} min would have moved to {cfg.display(bm['to'])} but a MEETING claim covers it — meetings are never moved.",
                }
            )
        for bmc in blk["blocked_multi"]:
            blocked_flags.append(
                {
                    "type": "reassign_blocked_multi_client",
                    "client": blk["client"],
                    "from": bmc["start"].isoformat(),
                    "to": bmc["end"].isoformat(),
                    "minutes": bmc["minutes"],
                    "clients": bmc["clients"],
                    "detail": f"{bmc['minutes']:.1f} min names {len(bmc['clients'])} other clients ({', '.join(bmc['clients'])}) — no single place to move it, so it stays put.",
                }
            )
    out: dict = {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "generated_at": at.isoformat(),
        "algorithm_version": cfg.params.get("algorithm_version", "v1"),
        "params": {k: v for k, v in cfg.params.items() if not k.startswith("_")},
        "unattributed_minutes": round(res.unattributed_minutes, 1),
        "unattributed_by_label": {
            k: round(v / 60.0, 2) for k, v in res.unattributed_by_label.items()
        },
        "skipped_lines": res.skipped_lines,
        "reassign_applied": reassign,
        "flags": res.flags + reassign_flags + blocked_flags,
        "reassignment_summary": {
            "would_move": len(moves),
            "moved": len(applied),
            "blocked_meeting": sum((len(b["blocked_meeting"]) for b in blocks)),
            "blocked_multi_client": sum((len(b["blocked_multi"]) for b in blocks)),
        },
        "clients": {},
    }
    per = res.by_client()
    for slug in cfg.clients:
        buckets = per.get(slug)
        moved_out = out_min.get(slug, 0.0)
        moved_in = in_min.get(slug, 0.0)
        buckets = buckets or {ATTENDED: 0.0, AGENT_ONLY: 0.0, CONTESTED: 0.0}
        billable_h = max(
            0.0, (billable_minutes(res, cfg, slug) - moved_out + moved_in) / 60.0
        )
        target = cfg.target_for(slug, at.date() if start <= at.date() <= end else end)
        bnd, delta, note = band(
            cfg, billable_h, target, min(max(at, a), b - timedelta(seconds=1))
        )
        rounding = cfg.clients[slug].get("billing", {}).get("rounding", "none")
        out["clients"][slug] = {
            "display": cfg.display(slug),
            "short": cfg.short(slug),
            "billable_hours": round(billable_h, 3),
            "billable_hours_rounded": round_period(billable_h, rounding),
            "attended_hours": round(buckets.get(ATTENDED, 0.0) / 60.0, 3),
            "agent_only_hours": round(buckets.get(AGENT_ONLY, 0.0) / 60.0, 3),
            "contested_hours": round(buckets.get(CONTESTED, 0.0) / 60.0, 3),
            "reassigned_out_hours": round(moved_out / 60.0, 3),
            "reassigned_in_hours": round(moved_in / 60.0, 3),
            "target_hours": (target or {}).get("hours_per_week"),
            "target_kind": (target or {}).get("kind"),
            "band": bnd,
            "pace_delta_hours": round(delta, 2),
            "note": note,
            "agent_only_policy": cfg.agent_only_policy(slug),
            "billable": cfg.is_billable(slug),
            "bills_to": cfg.bills_to(slug),
            "billed_with": [c for c in cfg.billing_group(slug) if c != slug],
            "by_tag": {
                k: round(v / 60.0, 2) for k, v in sorted(res.by_tag(slug).items())
            },
            "by_label": {
                k: round(v / 60.0, 2)
                for k, v in sorted(res.by_label(slug).items(), key=lambda kv: -kv[1])
            },
            "by_day": {},
        }
    for s in res.spans:
        if s.client not in out["clients"] or s.klass == CONTESTED:
            continue
        policy = cfg.agent_only_policy(s.client)
        if s.klass == AGENT_ONLY and policy in ("review", "never"):
            continue
        mins = s.minutes - _overlap_minutes(
            s.start, s.end, out_windows.get(s.client, [])
        )
        if mins <= 0:
            continue
        day = s.start.date().isoformat()
        d = out["clients"][s.client]["by_day"]
        d[day] = round(d.get(day, 0.0) + mins / 60.0, 2)
    for slug, windows in in_windows.items():
        if slug not in out["clients"]:
            continue
        d = out["clients"][slug]["by_day"]
        for day, mins in _minutes_by_day(windows).items():
            d[day] = round(d.get(day, 0.0) + mins / 60.0, 2)
    return out


ARROW = {GREEN: "●", AMBER: "▲", RED: "▲", NONE: "·"}


def _label_lines(by_label: dict, limit: int = 6) -> list[str]:
    items = [(k, h) for k, h in by_label.items() if h >= 0.05]
    out = [f"      · {str(k)[:46]:<48}{h:>5.2f} h" for k, h in items[:limit]]
    rest = sum((h for _, h in items[limit:]))
    if rest >= 0.05:
        out.append(
            f"      · {'(' + str(len(items) - limit) + ' more)':<48}{rest:>5.2f} h"
        )
    return out


def render_week(data: dict, cfg: Config, labels: bool = True) -> str:
    lines = [f"Week {data['from']} → {data['to']}", ""]
    for slug, c in data["clients"].items():
        tgt = f"/{c['target_hours']:g}" if c["target_hours"] else ""
        head = f"  {c['display']:<14} {c['billable_hours']:>5.2f}{tgt:<4} h"
        if c["band"] != NONE:
            sign = "+" if c["pace_delta_hours"] >= 0 else ""
            head += f"  {ARROW[c['band']]} {c['band']:<5} {sign}{c['pace_delta_hours']:.1f}h"
        if c["note"]:
            head += f"  — {c['note']}"
        lines.append(head)
        if c.get("bills_to"):
            lines.append(
                f"      ↳ tracked on its own, invoiced under {data['clients'].get(c['bills_to'], {}).get('display', c['bills_to'])}"
            )
        for child in c.get("billed_with") or []:
            ch = data["clients"].get(child)
            if ch:
                lines.append(
                    f"      ↳ invoice also carries {ch['billable_hours']:.2f} h tracked as {ch['display']}"
                )
        held_note = c["agent_only_hours"] > 0 and c["agent_only_policy"] in (
            "review",
            "never",
        )
        if c["by_tag"]:
            if held_note:
                word = "held" if c["agent_only_policy"] == "review" else "untracked"
                lines.append(
                    f"      breakdown below is RAW — it includes the {word} agent-only hours"
                )
            for tag, h in c["by_tag"].items():
                lines.append(f"      {tag:<18} {h:>5.2f} h")
        if c.get("by_label") and labels:
            lines += _label_lines(c["by_label"])
        if c["agent_only_hours"] > 0:
            if c["agent_only_policy"] == "review":
                lines.append(
                    f"      (agent-only {c['agent_only_hours']:.2f} h held for review)"
                )
            elif c["agent_only_policy"] == "never":
                lines.append(
                    f"      (agent-only {c['agent_only_hours']:.2f} h not tracked — still in the event log)"
                )
        if c.get("reassigned_out_hours") or c.get("reassigned_in_hours"):
            bits = []
            if c["reassigned_out_hours"]:
                bits.append(f"-{c['reassigned_out_hours']:.2f}h moved out")
            if c["reassigned_in_hours"]:
                bits.append(f"+{c['reassigned_in_hours']:.2f}h moved in")
            lines.append(f"      (reassigned: {', '.join(bits)} — see flags below)")
    if data["flags"]:
        lines += ["", f"  Review queue: {len(data['flags'])} item(s)"]
        for f in data["flags"][:8]:
            lines.append(
                f"    [{f['type']}] {f.get('client', '')} {f.get('minutes', '')} {f.get('from', '')[11:16]}-{f.get('to', '')[11:16]}"
            )
    if data["unattributed_minutes"] > 0:
        lines.append(
            f"\n  Unattributed: {data['unattributed_minutes'] / 60:.1f} h  (active, no client owns the path — map it or leave it)"
        )
        lines += _label_lines(data.get("unattributed_by_label") or {})
    if data["skipped_lines"]:
        lines.append(f"  WARNING: {data['skipped_lines']} unparseable log line(s)")
    return "\n".join(lines)


WORKLOG_ITEMS_PER_BLOCK = 12


def _blocks(res, cfg, gap_min: float) -> list[dict]:
    gap = timedelta(minutes=gap_min)
    live = [s for s in res.spans if s.klass != CONTESTED]
    spans_by_client: dict = {}
    for s in live:
        spans_by_client.setdefault(s.client, []).append((s.start, s.end))

    def _someone_else_owns(client, lo, hi) -> bool:
        if hi <= lo:
            return False
        for other, intervals in spans_by_client.items():
            if other == client:
                continue
            for start_t, end_t in intervals:
                if start_t < hi and end_t > lo:
                    return True
        return False

    out: list[dict] = []
    for s in sorted(live, key=lambda x: (x.client, x.start)):
        if (
            out
            and out[-1]["client"] == s.client
            and (s.start - out[-1]["end"] <= gap)
            and (not _someone_else_owns(s.client, out[-1]["end"], s.start))
        ):
            out[-1]["end"] = max(out[-1]["end"], s.end)
            out[-1]["klasses"].add(s.klass)
            out[-1]["tags"].add(s.tag)
        else:
            out.append(
                {
                    "client": s.client,
                    "start": s.start,
                    "end": s.end,
                    "klasses": {s.klass},
                    "tags": {s.tag},
                    "items": [],
                    "undescribed": {},
                    "foreign": {},
                    "evidence": 0,
                    "evidence_seq": [],
                    "moves": [],
                    "blocked_meeting": [],
                    "blocked_multi": [],
                }
            )
    out.sort(key=lambda b: b["start"])
    return out


def _attach_evidence(blocks: list[dict], events, cfg) -> int:
    from .descriptor import LIVENESS_KINDS

    i = 0
    covered = 0
    for ev in events:
        if ev.kind in LIVENESS_KINDS or ev.kind in ("front", "heartbeat"):
            continue
        while i < len(blocks) and blocks[i]["end"] <= ev.t:
            i += 1
        j = i
        while j < len(blocks) and blocks[j]["start"] <= ev.t:
            if blocks[j]["start"] <= ev.t < blocks[j]["end"]:
                blk = blocks[j]
                d = ev.descriptor
                blk["evidence"] += 1
                if d.ok:
                    own, _via = resolve_client(ev, cfg)
                    if own and own != blk["client"]:
                        blk["foreign"][own] = blk["foreign"].get(own, 0) + 1
                        blk["evidence_seq"].append((ev.t, "foreign", own))
                        break
                    if own == blk["client"]:
                        blk["evidence_seq"].append((ev.t, "own", None))
                    key = d.line()
                    found = next((it for it in blk["items"] if it["what"] == key), None)
                    if found:
                        found["count"] += 1
                        found["last"] = ev.t
                    else:
                        blk["items"].append(
                            {
                                "what": key,
                                "action": d.action,
                                "count": 1,
                                "first": ev.t,
                                "last": ev.t,
                                "source": d.source,
                            }
                        )
                    covered += 1
                elif not d.liveness:
                    why = d.unavailable or "unknown"
                    blk["undescribed"][why] = blk["undescribed"].get(why, 0) + 1
                break
            j += 1
    return covered


MOVE_THRESHOLD_MIN = 15


def _merge_intervals(
    ivals: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    out: list[list[datetime]] = []
    for s, e in sorted(ivals):
        if e <= s:
            continue
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _subtract_intervals(
    start: datetime, end: datetime, blockers: list[tuple[datetime, datetime]]
) -> list[tuple[datetime, datetime]]:
    pieces = [(start, end)]
    for b0, b1 in blockers:
        nxt = []
        for p0, p1 in pieces:
            lo, hi = (max(p0, b0), min(p1, b1))
            if hi <= lo:
                nxt.append((p0, p1))
                continue
            if p0 < lo:
                nxt.append((p0, lo))
            if hi < p1:
                nxt.append((hi, p1))
        pieces = nxt
    return [p for p in pieces if p[1] > p[0]]


def _foreign_runs(blk: dict, max_gap: timedelta) -> list[dict]:
    runs: list[dict] = []
    cur: dict | None = None
    for t, kind, other in blk["evidence_seq"]:
        if cur is not None and t - cur["last"] > max_gap:
            runs.append(
                {"start": cur["start"], "end": cur["last"], "clients": cur["clients"]}
            )
            cur = None
        if kind == "foreign":
            if cur is None:
                cur = {"start": t, "clients": set(), "last": t}
            cur["clients"].add(other)
            cur["last"] = t
        elif kind == "own" and cur is not None:
            runs.append({"start": cur["start"], "end": t, "clients": cur["clients"]})
            cur = None
    if cur is not None:
        end = cur["last"] if blk["end"] - cur["last"] > max_gap else blk["end"]
        runs.append({"start": cur["start"], "end": end, "clients": cur["clients"]})
    return runs


def _reassignment_runs(
    blocks: list[dict],
    meeting_ivals: list[tuple[datetime, datetime]],
    max_gap: timedelta,
    threshold_min: float = MOVE_THRESHOLD_MIN,
) -> None:
    for blk in blocks:
        blk["moves"], blk["blocked_meeting"], blk["blocked_multi"] = ([], [], [])
        for run in _foreign_runs(blk, max_gap):
            clients = run["clients"]
            raw_minutes = (run["end"] - run["start"]).total_seconds() / 60.0
            free = _subtract_intervals(run["start"], run["end"], meeting_ivals)
            free_minutes = sum(((e - s).total_seconds() / 60.0 for s, e in free))
            if len(clients) != 1:
                if raw_minutes >= threshold_min:
                    blk["blocked_multi"].append(
                        {
                            "start": run["start"],
                            "end": run["end"],
                            "minutes": round(raw_minutes, 2),
                            "clients": sorted(clients),
                        }
                    )
                continue
            target = next(iter(clients))
            if free_minutes < threshold_min:
                if raw_minutes >= threshold_min:
                    blk["blocked_meeting"].append(
                        {
                            "start": run["start"],
                            "end": run["end"],
                            "minutes": round(raw_minutes, 2),
                            "protected_minutes": round(raw_minutes - free_minutes, 2),
                            "to": target,
                        }
                    )
                continue
            for s, e in free:
                blk["moves"].append(
                    {
                        "from": blk["client"],
                        "to": target,
                        "start": s,
                        "end": e,
                        "minutes": round((e - s).total_seconds() / 60.0, 2),
                    }
                )


def _reassignment_deltas(moves: list[dict], res: Result, cfg: Config) -> list[dict]:
    applied: list[dict] = []
    for mv in moves:
        host, target, w0, w1 = (mv["from"], mv["to"], mv["start"], mv["end"])
        policy = cfg.agent_only_policy(host)
        for s in res.spans:
            if s.client != host or s.klass == CONTESTED:
                continue
            if s.klass == AGENT_ONLY and policy in ("review", "never"):
                continue
            lo, hi = (max(s.start, w0), min(s.end, w1))
            if hi <= lo:
                continue
            applied.append(
                {
                    "from": host,
                    "to": target,
                    "start": lo,
                    "end": hi,
                    "minutes": round((hi - lo).total_seconds() / 60.0, 2),
                }
            )
    return applied


def _overlap_minutes(
    a0: datetime, a1: datetime, windows: list[tuple[datetime, datetime]]
) -> float:
    total = 0.0
    for w0, w1 in windows:
        lo, hi = (max(a0, w0), min(a1, w1))
        if hi > lo:
            total += (hi - lo).total_seconds() / 60.0
    return total


def _minutes_by_day(windows: list[tuple[datetime, datetime]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for w0, w1 in windows:
        cur = w0
        while cur < w1:
            day_start = cur.replace(hour=0, minute=0, second=0, microsecond=0)
            day_end = day_start + timedelta(days=1)
            seg_end = min(w1, day_end)
            mins = (seg_end - cur).total_seconds() / 60.0
            if mins > 0:
                key = cur.date().isoformat()
                out[key] = out.get(key, 0.0) + mins
            cur = seg_end
    return out


def worklog(
    cfg: Config,
    start: date,
    end: date,
    client: str | None = None,
    at: datetime | None = None,
    reassign: bool = True,
) -> dict:
    a, b = range_bounds(start, end)
    events, skipped = read(a, b)
    at = at or datetime.now().astimezone()
    res = attribute(events, cfg, a, b, skipped=skipped, now=at, clamp_meetings=True)
    blocks = _blocks(res, cfg, cfg.params.get("idle_gap_min", 15))
    covered = _attach_evidence(blocks, events, cfg)
    meeting_ivals = _merge_intervals(
        [(c.start, c.end) for c in _build_meetings(events, cfg)]
    )
    _reassignment_runs(
        blocks, meeting_ivals, timedelta(minutes=cfg.params.get("idle_gap_min", 15))
    )
    moves = [mv for blk in blocks for mv in blk["moves"]]
    applied = _reassignment_deltas(moves, res, cfg) if reassign else []
    host_blocks = list(blocks)
    moved_out_by_block: dict[int, list[tuple[datetime, datetime]]] = {}
    synthetic: list[dict] = []
    for ap in applied:
        for blk in host_blocks:
            if blk["client"] == ap["from"] and blk["start"] <= ap["start"] < blk["end"]:
                moved_out_by_block.setdefault(id(blk), []).append(
                    (ap["start"], ap["end"])
                )
                break
        synthetic.append(
            {
                "client": ap["to"],
                "start": ap["start"],
                "end": ap["end"],
                "klasses": {ATTENDED},
                "tags": {"reassigned"},
                "items": [],
                "undescribed": {},
                "foreign": {},
                "evidence": 0,
                "evidence_seq": [],
                "moves": [],
                "blocked_meeting": [],
                "blocked_multi": [],
                "reassigned_from": ap["from"],
            }
        )
    blocks = sorted(host_blocks + synthetic, key=lambda bl: (bl["start"], bl["client"]))
    if client:
        blocks = [bl for bl in blocks if bl["client"] == client]
    out_blocks = []
    for blk in blocks:
        items = sorted(blk["items"], key=lambda it: (-it["count"], it["first"]))
        own_n = sum((it["count"] for it in blk["items"]))
        moved_out = moved_out_by_block.get(id(blk), [])
        moved_out_minutes = round(
            sum(((e - s).total_seconds() / 60.0 for s, e in moved_out)), 1
        )
        total_minutes = (blk["end"] - blk["start"]).total_seconds() / 60.0
        out_blocks.append(
            {
                "client": blk["client"],
                "display": cfg.display(blk["client"]),
                "date": blk["start"].date().isoformat(),
                "from": blk["start"].strftime("%H:%M"),
                "to": blk["end"].strftime("%H:%M"),
                "minutes": round(max(0.0, total_minutes - moved_out_minutes), 1),
                "klass": "agent_only" if blk["klasses"] == {AGENT_ONLY} else "attended",
                "tags": sorted((t for t in blk["tags"] if t and t != "unspecified")),
                "items": items[:WORKLOG_ITEMS_PER_BLOCK],
                "items_omitted": max(0, len(items) - WORKLOG_ITEMS_PER_BLOCK),
                "evidence_events": blk["evidence"],
                "undescribed": dict(
                    sorted(blk["undescribed"].items(), key=lambda kv: -kv[1])
                ),
                "foreign": dict(sorted(blk["foreign"].items(), key=lambda kv: -kv[1])),
                "own_evidence": own_n,
                "reassigned_from": blk.get("reassigned_from"),
                "moved_out_minutes": moved_out_minutes,
                "moved_out": [
                    {"from": s.strftime("%H:%M"), "to": e.strftime("%H:%M")}
                    for s, e in moved_out
                ],
                "moves": [
                    {
                        "to": cfg.display(mv["to"]),
                        "to_slug": mv["to"],
                        "from": mv["start"].strftime("%H:%M"),
                        "to_ts": mv["end"].strftime("%H:%M"),
                        "minutes": mv["minutes"],
                    }
                    for mv in blk["moves"]
                ],
                "blocked_meeting": [
                    {
                        "minutes": bm["minutes"],
                        "to": cfg.display(bm["to"]),
                        "from": bm["start"].strftime("%H:%M"),
                        "to_ts": bm["end"].strftime("%H:%M"),
                    }
                    for bm in blk["blocked_meeting"]
                ],
                "blocked_multi": [
                    {
                        "minutes": bmc["minutes"],
                        "clients": [cfg.display(c) for c in bmc["clients"]],
                        "from": bmc["start"].strftime("%H:%M"),
                        "to_ts": bmc["end"].strftime("%H:%M"),
                    }
                    for bmc in blk["blocked_multi"]
                ],
            }
        )
    from .descriptor import coverage

    foreign_total: dict[str, int] = {}
    for bl in out_blocks:
        for k, v in bl["foreign"].items():
            foreign_total[k] = foreign_total.get(k, 0) + v
    reassigned_minutes = round(sum((ap["minutes"] for ap in applied)), 1)
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "generated_at": at.isoformat(),
        "client": client,
        "blocks": out_blocks,
        "skipped_lines": skipped,
        "foreign_evidence": dict(sorted(foreign_total.items(), key=lambda kv: -kv[1])),
        "coverage": coverage(events),
        "described_events_in_blocks": covered,
        "reassign_applied": reassign,
        "reassigned_minutes": reassigned_minutes,
        "reassignment_summary": {
            "would_move": len(moves),
            "moved": len(applied),
            "blocked_meeting": sum((len(b["blocked_meeting"]) for b in host_blocks)),
            "blocked_multi_client": sum((len(b["blocked_multi"]) for b in host_blocks)),
        },
        "note": f"Work log, not an invoice. Hours are as attributed by algorithm {cfg.params.get('algorithm_version', 'v1')}.",
    }


def render_worklog(data: dict) -> str:
    applied_verb = (
        "MOVED" if data.get("reassign_applied", True) else "WOULD MOVE (--no-reassign)"
    )
    lines = [
        f"Work log {data['from']} → {data['to']}"
        + (f"  ({data['client']})" if data["client"] else ""),
        "",
    ]
    day = None
    total = 0.0
    for b in data["blocks"]:
        if b["date"] != day:
            day = b["date"]
            lines.append(f"{day}")
        total += b["minutes"]
        head = f"  {b['from']}–{b['to']}  {b['minutes'] / 60:>4.2f} h  {b['display']}"
        if b["klass"] == "agent_only":
            head += "  (agent-only)"
        if b["tags"]:
            head += "  [" + ", ".join(b["tags"]) + "]"
        if b.get("reassigned_from"):
            head += f"  — REASSIGNED from {b['reassigned_from']}"
        lines.append(head)
        for it in b["items"]:
            n = f" ×{it['count']}" if it["count"] > 1 else ""
            lines.append(f"        · {it['what']}{n}")
        if b["items_omitted"]:
            lines.append(f"        · … {b['items_omitted']} further distinct actions")
        for why, n in b["undescribed"].items():
            lines.append(f"        ! {n} event(s) NOT captured: {why}")
        for other, n in b["foreign"].items():
            lines.append(
                f"        ! {n} event(s) here name {other}'s work, not {b['display']}'s — withheld from the items above"
            )
        for mv in b.get("moves", []):
            lines.append(
                f"        -> {applied_verb} {mv['minutes']:.1f} min ({mv['from']}–{mv['to_ts']}) to {mv['to']} — contiguous {mv['to']} evidence >= 15 min"
            )
        for bm in b.get("blocked_meeting", []):
            lines.append(
                f"        ! NOT MOVED: {bm['minutes']:.1f} min ({bm['from']}–{bm['to_ts']}) names {bm['to']}'s work, but a MEETING claim covers it — meetings always get full credit, never moved"
            )
        for bmc in b.get("blocked_multi", []):
            lines.append(
                f"        ! NOT MOVED: {bmc['minutes']:.1f} min ({bmc['from']}–{bmc['to_ts']}) names {len(bmc['clients'])} other clients ({', '.join(bmc['clients'])}) — no single place to move it"
            )
        if b.get("moved_out"):
            for w in b["moved_out"]:
                lines.append(f"        (moved out {w['from']}–{w['to']} — see above)")
        if not b["items"] and (not b["undescribed"]):
            lines.append("        · (no description recorded for this block)")
    cov = data["coverage"]
    lines += ["", f"  Total: {total / 60:.2f} h across {len(data['blocks'])} block(s)"]
    lines += [
        f"  Descriptor coverage: {cov['described']}/{cov['describable_events']} events ({cov['pct']}%)"
    ]
    for why, n in cov["reasons"].items():
        lines.append(f"    not captured — {why}: {n}")
    if data.get("foreign_evidence"):
        lines.append(
            "\n  ATTRIBUTION CONFLICTS — minutes attributed here whose artifacts name another client:"
        )
        for other, n in data["foreign_evidence"].items():
            lines.append(
                f"    {other}: {n} event(s). See MOVED/NOT MOVED lines above for which of these minutes actually reassigned."
            )
    if data["skipped_lines"]:
        lines.append(f"  WARNING: {data['skipped_lines']} unparseable log line(s)")
    if not data.get("reassign_applied", True):
        lines.append(
            "\n  NOTE: --no-reassign — this run does NOT apply evidence reassignment; WOULD MOVE lines above show what a reassigning run would move."
        )
    lines.append("\n  Work log, not an invoice.")
    return "\n".join(lines)
