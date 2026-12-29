from __future__ import annotations
import subprocess

_FRONT_APP = 'tell application "System Events" to get name of first process whose frontmost is true'
_FRONT_TITLE = 'tell application "System Events" to tell (first process whose frontmost is true) to get name of front window'


def _classify(stderr: str, code: int) -> str:
    e = (stderr or "").lower()
    if "not allowed assistive" in e or "assistive access" in e or "-25211" in e:
        return "accessibility_permission_denied"
    if "not authorized" in e or "-1743" in e or "-10004" in e:
        return "automation_permission_denied"
    if "-1728" in e or "-1719" in e or "get window" in e or ("invalid index" in e):
        return "no_front_window"
    if "-1712" in e or "timed out" in e:
        return "apple_event_timeout"
    if "-600" in e or "-609" in e or "not running" in e:
        return "app_not_running"
    return f"osascript_error_{code}"


def _osa(script: str, timeout: float = 3.0) -> tuple[str | None, str | None]:
    try:
        r = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return (None, "osascript_timeout")
    except Exception as exc:
        return (None, f"osascript_unavailable_{type(exc).__name__}")
    out = (r.stdout or "").strip()
    if out:
        return (out, None)
    return (None, _classify(r.stderr, r.returncode))


def hid_idle_seconds() -> int | None:
    try:
        r = subprocess.run(
            ["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=3.0
        )
        for line in r.stdout.splitlines():
            if "HIDIdleTime" in line:
                return int(int(line.rsplit("=", 1)[1].strip()) / 1000000000)
    except Exception:
        return None
    return None


def capture(cfg):
    """Only persist the matched project. Never store titles, URLs or app names."""
    from .config import title_is_a_topic_label
    from .events import append

    idle = hid_idle_seconds()
    if idle is None:
        return "idle sensor unavailable"
    if idle >= cfg.params["hid_idle_threshold_s"]:
        return "idle"
    app, error = _osa(_FRONT_APP)
    if error:
        return error
    title, error = _osa(_FRONT_TITLE)
    if error:
        return error
    if title_is_a_topic_label(app, title):
        return "skipped chat title"
    slug = cfg.client_for_text(title)
    if not slug:
        return "no match"
    append({"src": "poller", "kind": "front", "matched": True, "client": slug})
    return "matched " + slug
