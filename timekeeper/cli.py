from __future__ import annotations
import argparse
import json
import sys
from datetime import date, datetime, timedelta
from . import config as cfgmod
from . import report as rpt
from .events import append, now, open_before


def _parse_when(s: str, ref: date | None = None) -> datetime:
    ref = ref or date.today()
    s = s.strip().lower()
    for fmt in ("%H:%M", "%I:%M%p", "%I%p"):
        try:
            t = datetime.strptime(s, fmt).time()
            return datetime.combine(ref, t).astimezone()
        except ValueError:
            pass
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.astimezone()


def _resolve_client(cfg, name: str) -> str:
    if name in cfg.clients:
        return name
    low = name.lower()
    hits = [
        s
        for s, c in cfg.clients.items()
        if low
        in (
            s.lower(),
            str(c.get("short", "")).lower(),
            str(c.get("display", "")).lower(),
        )
    ]
    if len(hits) == 1:
        return hits[0]
    hits = [s for s in cfg.clients if s.lower().startswith(low)]
    if len(hits) == 1:
        return hits[0]
    raise SystemExit(f"tt: unknown client {name!r}. Known: {', '.join(cfg.clients)}")


def _open_manual(cfg):
    return open_before(now())


def cmd_start(args, cfg):
    slug = _resolve_client(cfg, args.client)
    allowed = cfg.tags_for(slug).get("allowed") or []
    if args.tag and allowed and (args.tag not in allowed):
        print(
            f"tt: warning — tag {args.tag!r} not in {slug} allowed list {allowed}",
            file=sys.stderr,
        )
    prev = _open_manual(cfg)
    if prev:
        append(
            {
                "src": "manual",
                "kind": "stop",
                "client": prev.client,
                "meta": {"reason": "switched"},
            }
        )
    append(
        {
            "src": "manual",
            "kind": "start",
            "client": slug,
            "tag": args.tag,
            "meta": {"note": args.message, "offline": bool(args.offline)},
        }
    )
    extra = f" [{args.tag}]" if args.tag else ""
    extra += " (offline)" if args.offline else ""
    print(f"tt: started {cfg.display(slug)}{extra}")


def cmd_stop(args, cfg):
    prev = _open_manual(cfg)
    if not prev:
        print("tt: no manual timer running")
        return
    append({"src": "manual", "kind": "stop", "client": prev.client})
    print(f"tt: stopped {cfg.display(prev.client)}")


def cmd_add(args, cfg):
    slug = _resolve_client(cfg, args.client)
    on = date.fromisoformat(args.date) if args.date else date.today()
    if "-" not in args.span:
        raise SystemExit("tt add: span must look like 14:00-15:30")
    lo, hi = args.span.split("-", 1)
    s, e = (_parse_when(lo, on), _parse_when(hi, on))
    if e == s:
        raise SystemExit("Start and end cannot be equal")
    if e < s:
        e += timedelta(days=1)
    append(
        {
            "src": "manual",
            "kind": "add",
            "client": slug,
            "tag": args.tag,
            "start": s.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "end": e.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "meta": {"note": args.message, "offline": True},
        }
    )
    print(
        f"tt: added {(e - s).total_seconds() / 3600:.2f}h to {cfg.display(slug)} on {on}"
    )


def cmd_note(args, cfg):
    slug = _resolve_client(cfg, args.client) if args.client else None
    append(
        {
            "src": "manual",
            "kind": "note",
            "client": slug,
            "tag": args.tag,
            "meta": {"note": args.message},
        }
    )
    print("tt: noted")


def cmd_tag(args, cfg):
    prev = _open_manual(cfg)
    slug = (
        _resolve_client(cfg, args.client)
        if args.client
        else prev.client
        if prev
        else None
    )
    if not slug:
        raise SystemExit("tt tag: no running timer; pass --client")
    append({"src": "manual", "kind": "tag", "client": slug, "tag": args.tag})
    print(f"tt: {cfg.display(slug)} tagged {args.tag}")


def snapshot(cfg, reassign=True):
    today = date.today()
    mon, sun = rpt.week_bounds(today)
    data = rpt.compute(cfg, mon, sun, reassign=reassign)
    running = _open_manual(cfg)
    data["running"] = (
        {"client": running.client, "since": running.t.isoformat(), "tag": running.tag}
        if running
        else None
    )
    return data


def cmd_status(args, cfg):
    data = snapshot(cfg, args.reassign)
    running = _open_manual(cfg)
    if args.json:
        print(json.dumps(data, default=str))
        return
    print(rpt.render_week(data, cfg))
    if running:
        mins = (now() - running.t).total_seconds() / 60
        print(f"\n  running: {cfg.display(running.client)} for {mins:.0f} min")


def cmd_week(args, cfg):
    ref = date.fromisoformat(args.date) if args.date else date.today()
    if args.last:
        ref -= timedelta(days=7)
    mon, sun = rpt.week_bounds(ref)
    data = rpt.compute(cfg, mon, sun, reassign=args.reassign)
    if args.client:
        slug = _resolve_client(cfg, args.client)
        data["clients"] = {k: v for k, v in data["clients"].items() if k == slug}
    print(
        json.dumps(data, default=str)
        if args.json
        else rpt.render_week(data, cfg, labels=getattr(args, "labels", False))
    )


def cmd_log(args, cfg):
    slug = _resolve_client(cfg, args.client) if args.client else None
    if args.month:
        try:
            y, m = (int(x) for x in args.month.split("-"))
        except ValueError:
            raise SystemExit("tt log: --month must be YYYY-MM, e.g. 2026-08")
        start = date(y, m, 1)
        end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    elif args.date:
        start = end = date.fromisoformat(args.date)
    else:
        ref = date.today() - timedelta(days=7 if args.last else 0)
        start, end = rpt.week_bounds(ref)
    data = rpt.worklog(cfg, start, end, client=slug, reassign=args.reassign)
    print(json.dumps(data, default=str) if args.json else rpt.render_worklog(data))


def cmd_review(args, cfg):
    mon, sun = rpt.week_bounds(date.today())
    data = rpt.compute(cfg, mon, sun)
    if not data["flags"]:
        print("tt: review queue empty")
        return
    print(f"tt: {len(data['flags'])} item(s) need a decision\n")
    for i, f in enumerate(data["flags"], 1):
        print(
            f"{i}. [{f['type']}] {f.get('client', '(contested)')} {f.get('from', '')[11:16]}–{f.get('to', '')[11:16]} {f.get('minutes', 0)} min {f.get('detail', '')}"
        )
    print("\n  Accept with:  tt add <client> <HH:MM-HH:MM> -m 'reviewed'")
    print("  Ignore: do nothing — unreviewed agent-only time never bills.")


def _configure_common(args) -> dict:
    return {"source": args.source, "session": args.session}


def cmd_configure_project(args, cfg):
    from .config_update import ConfigUpdateError, configure_project

    try:
        result = configure_project(
            args.slug,
            args.display,
            short=args.short,
            paths=args.path,
            attendee_domains=[],
            calendar_titles=[],
            web_titles=args.web_title_keyword,
            url_patterns=[],
            **_configure_common(args),
        )
    except ConfigUpdateError as exc:
        raise SystemExit(f"tt configure project: {exc}") from exc
    print(json.dumps(result, indent=2, sort_keys=True))


def cmd_configure_target(args, cfg):
    if not args.end and (args.hours is None or args.kind is None):
        raise SystemExit(
            "tt configure target: --hours and --kind are required unless --end"
        )
    if args.end and args.hours is not None:
        raise SystemExit("tt configure target: --end cannot be combined with --hours")
    from .config_update import ConfigUpdateError, configure_target

    try:
        result = configure_target(
            args.slug,
            args.effective_from,
            args.hours,
            args.kind,
            end=args.end,
            note=args.note,
            **_configure_common(args),
        )
    except ConfigUpdateError as exc:
        raise SystemExit(f"tt configure target: {exc}") from exc
    print(json.dumps(result, indent=2, sort_keys=True))


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="tt", description="Timekeeper — project time tracking"
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("start", help="start a manual timer")
    p.add_argument("client")
    p.add_argument("--tag")
    p.add_argument("-m", "--message")
    p.add_argument(
        "--offline",
        action="store_true",
        help="do not idle-trim (in-person meeting, phone call)",
    )
    p.set_defaults(fn=cmd_start)
    p = sub.add_parser("stop", help="stop the running manual timer")
    p.set_defaults(fn=cmd_stop)
    p = sub.add_parser(
        "add", help="add time retroactively, e.g. tt add demo 14:00-15:30"
    )
    p.add_argument("client")
    p.add_argument("span")
    p.add_argument("--date")
    p.add_argument("--tag")
    p.add_argument("-m", "--message")
    p.set_defaults(fn=cmd_add)
    p = sub.add_parser("note", help="annotate the record")
    p.add_argument("-c", "--client")
    p.add_argument("--tag")
    p.add_argument("-m", "--message", required=True)
    p.set_defaults(fn=cmd_note)
    p = sub.add_parser("tag", help="set the workstream tag on the running timer")
    p.add_argument("tag")
    p.add_argument("-c", "--client")
    p.set_defaults(fn=cmd_tag)
    reassign_help = "do not reassign contiguous >=15min foreign-evidence runs to the client they name (totals from before evidence reassignment, for comparison)"
    p = sub.add_parser("status", help="this week + what is running")
    p.add_argument("--json", action="store_true")
    p.add_argument(
        "--no-reassign", dest="reassign", action="store_false", help=reassign_help
    )
    p.set_defaults(fn=cmd_status, reassign=True)
    p = sub.add_parser("week", help="week report")
    p.add_argument("client", nargs="?")
    p.add_argument("--date")
    p.add_argument("--last", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument(
        "--no-reassign", dest="reassign", action="store_false", help=reassign_help
    )
    p.add_argument(
        "--no-labels",
        dest="labels",
        action="store_false",
        help="hide the per-client breakdown of WHAT the hours were (it is always present in --json either way)",
    )
    p.set_defaults(fn=cmd_week, reassign=True, labels=True)
    p = sub.add_parser("log", help="line-item work log (what was done, not just hours)")
    p.add_argument("client", nargs="?")
    p.add_argument("--date")
    p.add_argument("--month", help="YYYY-MM")
    p.add_argument("--last", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument(
        "--no-reassign", dest="reassign", action="store_false", help=reassign_help
    )
    p.set_defaults(fn=cmd_log, reassign=True)
    p = sub.add_parser("review", help="show the review queue")
    p.set_defaults(fn=cmd_review)
    p = sub.add_parser(
        "configure", help="safely apply an explicit project or weekly-hours fact"
    )
    configure_sub = p.add_subparsers(dest="configure_cmd", required=True)
    p = configure_sub.add_parser(
        "project",
        help="create/enrich a project; matchers optional, billing never inferred",
    )
    p.add_argument("slug")
    p.add_argument("--display", required=True)
    p.add_argument("--short")
    p.add_argument("--path", action="append", default=[])

    p.add_argument("--web-title-keyword", action="append", default=[])

    p.add_argument("--source", default="conversation")
    p.add_argument("--session")
    p.set_defaults(fn=cmd_configure_project)
    p = configure_sub.add_parser(
        "target", help="append one explicit dated weekly-hours expectation"
    )
    p.add_argument("slug")
    p.add_argument(
        "--from",
        dest="effective_from",
        required=True,
        help="effective date, YYYY-MM-DD",
    )
    p.add_argument("--hours", type=float, help="weekly hours (required unless --end)")
    p.add_argument(
        "--kind",
        choices=("cap", "commitment"),
        help="required unless --end (then defaults to the prior target's kind)",
    )
    p.add_argument(
        "--end",
        action="store_true",
        help="end the weekly target from --from: no expectation after that date",
    )
    p.add_argument("--note")
    p.add_argument("--source", default="conversation")
    p.add_argument("--session")
    p.set_defaults(fn=cmd_configure_target)
    args = ap.parse_args(argv)
    args.fn(args, cfgmod.load())


if __name__ == "__main__":
    main()
