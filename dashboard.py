"""Small, self-contained HTML renderer for ``tt status --json`` snapshots."""

from __future__ import annotations

from html import escape
from typing import Any


def _text(value: Any) -> str:
    return escape(str(value if value is not None else ""), quote=True)


def _hours(value: Any) -> float:
    try:
        return max(0.0, float(value or 0))
    except (TypeError, ValueError):
        return 0.0


def _num(value: Any, places: int = 1) -> str:
    return f"{_hours(value):,.{places}f}"


def render(d: dict) -> str:
    """Render a static weekly snapshot; omit free-form details that may be private."""
    clients = d.get("clients") if isinstance(d.get("clients"), dict) else {}
    running = d.get("running") if isinstance(d.get("running"), dict) else None
    flags = d.get("flags") if isinstance(d.get("flags"), list) else []
    total = sum(
        _hours(c.get("billable_hours")) for c in clients.values() if isinstance(c, dict)
    )
    targets = sum(
        _hours(c.get("target_hours")) for c in clients.values() if isinstance(c, dict)
    )
    date_range = ""
    if d.get("from") or d.get("to"):
        date_range = f"{_text(d.get('from', ''))} – {_text(d.get('to', ''))}"

    if running:
        run_client = clients.get(running.get("client"), {})
        run_name = run_client.get("display", running.get("client", "Timer running"))
        timer_html = (
            f'<div class="timer"><span class="pulse"></span>'
            f"<span><strong>{_text(run_name)}</strong> is running</span>"
            f'<span class="muted">since {_text(running.get("since", ""))}</span>'
            f"</div>"
        )
    else:
        timer_html = (
            '<div class="timer quiet"><span>◷</span><span>No timer running</span></div>'
        )

    rows: list[str] = []
    for slug, raw in clients.items():
        if not isinstance(raw, dict):
            continue
        name = raw.get("display") or raw.get("short") or slug
        worked = _hours(raw.get("billable_hours"))
        target = _hours(raw.get("target_hours"))
        pct = min(100.0, worked / target * 100.0) if target else 0.0
        band = str(raw.get("band", "none")).lower()
        tone = band if band in {"green", "amber", "red"} else "neutral"
        if target:
            progress = (
                f'<div class="track" role="progressbar" aria-label="Progress toward weekly target" '
                f'aria-valuemin="0" aria-valuemax="100" aria-valuenow="{pct:.0f}">'
                f'<span class="fill {tone}" style="width:{pct:.2f}%"></span></div>'
                f'<span class="target">{_num(target)} h {"cap" if raw.get("target_kind") == "cap" else "goal"}</span>'
            )
        else:
            progress = (
                '<div class="track empty"><span class="fill neutral" style="width:0%"></span></div>'
                '<span class="target">No weekly target</span>'
            )
        is_running = bool(running and running.get("client") == slug)
        rows.append(
            '<article class="project' + (" active" if is_running else "") + '">'
            '<div class="project-top"><div class="project-name">'
            + (
                '<span class="live-dot" aria-label="Timer running"></span>'
                if is_running
                else ""
            )
            + f'<h2>{_text(name)}</h2></div><div class="hours">{_num(worked, 2)}'
            "<small>hours</small></div></div>"
            f'<div class="progress">{progress}</div>'
            "</article>"
        )

    if not rows:
        rows.append(
            '<div class="empty-state">No project entries in this snapshot.</div>'
        )

    review_rows = []
    for item in flags:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type", "Review item")).replace("_", " ")
        project_key = item.get("client") or item.get("to_client") or ""
        project = clients.get(project_key, {}) if project_key else {}
        project_name = (
            project.get("display", project_key)
            if isinstance(project, dict)
            else project_key
        )
        minutes = item.get("minutes")
        amount = (
            f'<span class="review-minutes">{_num(minutes, 0)} min</span>'
            if minutes is not None
            else ""
        )
        review_rows.append(
            f"<li><span><strong>{_text(kind)}</strong>"
            f"{(' · ' + _text(project_name)) if project_name else ''}</span>{amount}</li>"
        )
    review_html = (
        '<section class="review card"><div class="section-head"><div><p class="eyebrow">ATTENTION</p>'
        f'<h2>Review queue <span class="count">{len(review_rows)}</span></h2></div>'
        '<span class="muted">Items needing a look</span></div>'
        + (
            "<ul>" + "".join(review_rows) + "</ul>"
            if review_rows
            else '<div class="clear"><span>✓</span> Nothing waiting for review</div>'
        )
        + "</section>"
    )

    period = (
        f"<span>{date_range}</span>" if date_range else "<span>Weekly snapshot</span>"
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>Weekly time snapshot</title>
<style>
:root {{ color-scheme: light; --ink:#17251f; --muted:#718078; --line:#e4ebe6; --green:#27845d; --canvas:#f5f8f5; }}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--canvas); color:var(--ink); font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
main {{ max-width:940px; margin:0 auto; padding:52px 24px 64px; }}
.mast {{ display:flex; justify-content:space-between; align-items:flex-end; gap:20px; margin-bottom:28px; }}
.eyebrow {{ margin:0 0 7px; color:var(--green); font-size:11px; font-weight:750; letter-spacing:.12em; }}
h1 {{ margin:0; font-size:clamp(28px,5vw,42px); letter-spacing:-.045em; line-height:1.1; }}
.range {{ color:var(--muted); white-space:nowrap; font-variant-numeric:tabular-nums; }}
.summary {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-bottom:14px; }}
.card,.project {{ background:white; border:1px solid var(--line); border-radius:14px; }}
.stat {{ padding:20px 22px; }} .stat-label {{ color:var(--muted); font-size:12px; font-weight:650; }}
.stat-number {{ margin-top:4px; font-size:29px; letter-spacing:-.04em; font-weight:720; font-variant-numeric:tabular-nums; }}
.stat-number small {{ margin-left:5px; color:var(--muted); font-size:13px; font-weight:500; letter-spacing:0; }}
.timer {{ min-height:62px; display:flex; align-items:center; gap:10px; padding:0 20px; background:#f0f7f2; border:1px solid #dcebe0; border-radius:12px; color:#285c40; }}
.timer.quiet {{ background:white; border-color:var(--line); color:var(--muted); }} .timer strong {{ color:var(--ink); }} .muted {{ color:var(--muted); font-size:12px; }}
.pulse,.live-dot {{ width:9px; height:9px; flex:none; border-radius:50%; background:#39a76e; }} .pulse {{ box-shadow:0 0 0 4px #39a76e22; }}
.section-head {{ display:flex; justify-content:space-between; align-items:center; gap:16px; margin:34px 2px 13px; }} .section-head h2 {{ margin:0; font-size:19px; letter-spacing:-.02em; }}
.project-list {{ display:grid; gap:10px; }} .project {{ padding:17px 20px 16px; }} .project.active {{ border-color:#b8dcc4; }}
.project-top {{ display:flex; align-items:center; justify-content:space-between; gap:14px; }} .project-name {{ display:flex; align-items:center; gap:10px; min-width:0; }}
.project h2 {{ margin:0; font-size:15px; font-weight:650; overflow-wrap:anywhere; }} .hours {{ display:flex; align-items:baseline; gap:5px; font-size:21px; font-weight:700; font-variant-numeric:tabular-nums; white-space:nowrap; }}
.hours small {{ color:var(--muted); font-size:11px; font-weight:500; }} .progress {{ display:grid; grid-template-columns:1fr auto; align-items:center; gap:12px; margin-top:13px; }}
.track {{ height:7px; overflow:hidden; background:#edf1ee; border-radius:99px; }} .track.empty {{ background:#f1f3f1; }} .fill {{ display:block; height:100%; border-radius:99px; }}
.fill.green {{ background:#48a575; }} .fill.amber {{ background:#d5a03c; }} .fill.red {{ background:#d46a62; }} .fill.neutral {{ background:#b9c5bd; }} .target {{ min-width:105px; color:var(--muted); text-align:right; font-size:11px; }}
.review {{ margin-top:28px; padding:20px 22px; }} .review .section-head {{ margin:0 0 12px; }} .count {{ display:inline-grid; place-items:center; min-width:23px; height:23px; margin-left:5px; padding:0 6px; border-radius:99px; background:#eef3ef; color:#4d6256; font-size:12px; vertical-align:2px; }}
.review ul {{ list-style:none; padding:0; margin:0; }} .review li {{ display:flex; justify-content:space-between; gap:14px; padding:11px 0; border-top:1px solid var(--line); font-size:13px; }} .review-minutes {{ color:var(--muted); white-space:nowrap; font-variant-numeric:tabular-nums; }}
.clear {{ padding:14px 0 2px; border-top:1px solid var(--line); color:var(--muted); font-size:13px; }} .clear span {{ margin-right:8px; color:var(--green); font-weight:800; }} .empty-state {{ padding:28px; border:1px dashed #d4dfd7; border-radius:14px; color:var(--muted); text-align:center; }} footer {{ margin-top:20px; color:#94a098; text-align:right; font-size:11px; }}
@media(max-width:560px) {{ main {{ padding:34px 15px 44px; }} .mast {{ display:block; }} .range {{ display:block; margin-top:12px; }} .summary {{ grid-template-columns:1fr 1fr; gap:9px; }} .stat {{ padding:15px; }} .stat-number {{ font-size:24px; }} .timer {{ flex-wrap:wrap; padding:13px 15px; }} .timer .muted {{ width:100%; padding-left:19px; }} .project {{ padding:15px; }} .section-head .muted {{ display:none; }} }}
</style>
</head>
<body><main>
<header class="mast"><div><p class="eyebrow">TIMEKEEPER / WEEKLY</p><h1>This week</h1></div><div class="range">{period}</div></header>
<section class="summary" aria-label="Weekly totals"><div class="card stat"><div class="stat-label">Tracked hours</div><div class="stat-number">{total:.2f}<small>h</small></div></div><div class="card stat"><div class="stat-label">Weekly targets</div><div class="stat-number">{targets:.1f}<small>h combined</small></div></div></section>
{timer_html}
<section><div class="section-head"><div><p class="eyebrow">PROJECTS</p><h2>Hours and weekly targets</h2></div><span class="muted">{len(rows) if clients else 0} projects</span></div><div class="project-list">{"".join(rows)}</div></section>
{review_html}
<footer>Updated {_text(d.get("generated_at", "")[:16].replace("T", " "))} · Reopen from Timekeeper to refresh</footer>
</main></body></html>"""
