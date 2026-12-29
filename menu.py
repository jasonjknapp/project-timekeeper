"""SwiftBar menu renderer for the standalone Timekeeper shim."""

from __future__ import annotations

import math
import os
import shlex
import urllib.parse


COLORS = {"green": "#2e9e4f", "amber": "#c98a00", "red": "#c0392b", "none": "#888888"}
GLYPHS = {"green": "●", "amber": "▲", "red": "▲", "none": "·"}


def _text(value: object) -> str:
    """Make dynamic text one harmless SwiftBar label."""
    s = str(value)
    s = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in s)
    return s.replace("|", "¦").replace("\n", " ").replace("\r", " ").strip()


def _number(value: object, default: float = 0.0) -> float:
    try:
        n = float(value)
        return n if math.isfinite(n) else default
    except (TypeError, ValueError):
        return default


def _arg(value: str) -> str:
    """Encode a SwiftBar parameter as a single value, including spaces."""
    return urllib.parse.quote(str(value), safe="")


def render(d: dict, tt: str) -> None:
    """Print a complete SwiftBar menu from ``tt status --json`` data."""
    tt = os.path.abspath(tt)
    clients = d.get("clients") if isinstance(d.get("clients"), dict) else {}
    running = d.get("running") if isinstance(d.get("running"), dict) else None
    run_slug = running.get("client") if running else None

    picked = run_slug if run_slug in clients else None
    if picked is None:
        targeted = [
            (slug, c)
            for slug, c in clients.items()
            if _number(c.get("target_hours")) > 0
        ]
        if targeted:
            picked = min(
                targeted, key=lambda pair: _number(pair[1].get("pace_delta_hours"))
            )[0]
        else:
            worked = [
                (slug, c)
                for slug, c in clients.items()
                if _number(c.get("billable_hours")) > 0 and c.get("billable")
            ]
            if not worked:
                worked = [
                    (slug, c)
                    for slug, c in clients.items()
                    if _number(c.get("billable_hours")) > 0
                ]
            if worked:
                picked = max(
                    worked, key=lambda pair: _number(pair[1].get("billable_hours"))
                )[0]

    if picked is not None:
        c = clients[picked]
        hours = _number(c.get("billable_hours"))
        target = _number(c.get("target_hours"))
        band = c.get("band", "none")
        glyph = "●" if run_slug == picked else GLYPHS.get(band, GLYPHS["none"])
        short = _text(c.get("short", picked))
        goal = f"/{target:g}" if target else ""
        print(
            f"{glyph} {short} {hours:.1f}{goal} | color={COLORS.get(band, COLORS['none'])}"
        )
    else:
        total = sum(_number(c.get("billable_hours")) for c in clients.values())
        print(f"⏱ {total:.1f}h" if total else "⏱ —")
    print("---")
    print(f"Open dashboard | bash={shlex.quote(tt)} param1=dashboard terminal=false")
    print("---")

    for slug, c in clients.items():
        # Include internal/nonbillable projects even when they have no time.
        display = _text(c.get("display", slug))
        hours = _number(c.get("billable_hours"))
        target = _number(c.get("target_hours"))
        delta = _number(c.get("pace_delta_hours"))
        band = c.get("band", "none")
        goal = f" / {target:g}" if target else ""
        pace = f"  {'+' if delta >= 0 else ''}{delta:.1f}h" if band != "none" else ""
        note = _text(c.get("note", ""))
        note_text = f"  — {note}" if note else ""
        print(
            f"{display}: {hours:.2f}{goal} h{pace}{note_text} | color={COLORS.get(band, COLORS['none'])}"
        )

        tags = c.get("by_tag", {})
        if isinstance(tags, dict):
            for tag, amount in tags.items():
                print(f"--{_text(tag)}: {_number(amount):.2f} h")
        held = _number(c.get("agent_only_hours"))
        if held > 0 and c.get("agent_only_policy") == "review":
            print(f"--agent-only held: {held:.2f} h | color=#888888")

        if run_slug == slug:
            print(
                f"--Stop | bash={shlex.quote(tt)} param1=stop terminal=false refresh=true"
            )
        else:
            print(
                f"--Start | bash={shlex.quote(tt)} param1=start param2={_arg(str(slug))} terminal=false refresh=true"
            )
        print(
            f"--View in dashboard | bash={shlex.quote(tt)} param1=dashboard terminal=false"
        )

    flags = d.get("flags", [])
    print("---")
    if flags:
        print(f"Review queue: {len(flags)} | color=#c98a00")
        print("--Not billed: the tracker declined to guess | color=#888888")
        print(
            f"--Open in dashboard | bash={shlex.quote(tt)} param1=dashboard terminal=false"
        )
        for flag in flags[:6]:
            if not isinstance(flag, dict):
                continue
            kind = _text(flag.get("type", "review"))
            client = _text(flag.get("client", ""))
            minutes = _text(flag.get("minutes", ""))
            print(f"--[{kind}] {client} {minutes} min")
    if _number(d.get("unattributed_minutes")) > 0:
        print(
            f"Unmapped: {_number(d.get('unattributed_minutes')) / 60:.1f} h | color=#888888"
        )
    print("Refresh | refresh=true")
