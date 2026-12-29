from __future__ import annotations
import json
import os
import re
from datetime import date, datetime
from pathlib import Path

CONFIG_DIR = (
    Path(os.environ.get("PROJECT_TIMEKEEPER_HOME", Path.home() / ".project-timekeeper"))
    .expanduser()
    .resolve()
)
CLIENTS_PATH = CONFIG_DIR / "clients.json"
PARAMS_PATH = CONFIG_DIR / "params.json"
STATE_DIR = CONFIG_DIR
UNASSIGNED = "unassigned"
_DRIVE_ID_RE = re.compile("/d/([A-Za-z0-9_-]{20,})")


def _strip_comments(obj):
    if isinstance(obj, dict):
        return {k: _strip_comments(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [_strip_comments(v) for v in obj]
    return obj


DEFAULT_PARAMS = {
    "algorithm_version": "v1",
    "slice_seconds": 60,
    "idle_gap_min": 1,
    "bridge_on_return": False,
    "attention_recency_min": 30,
    "hid_idle_threshold_s": 300,
    "poll_seconds": 30,
    "heartbeat_seconds": 60,
    "sleep_gap_min": 2,
    "contested_flag_min": 10,
    "band": {"green": [0.9, 1.1], "amber_low": 0.7, "amber_high": 1.2},
    "rounding": "period_total_down_0.1h",
    "client_priority": [],
}


def project_label(path: str | None) -> str | None:
    if not path:
        return None
    try:
        real = os.path.realpath(os.path.expanduser(path))
    except (OSError, ValueError):
        real = path
    parts = [p for p in real.split(os.sep) if p]
    _GROUPING = {
        "dev",
        "personal",
        "companies",
        "documents",
        "ai",
        "users",
        Path.home().name.lower(),
    }
    for i, part in enumerate(parts):
        if part not in (".worktrees", "worktrees"):
            continue
        if i > 0 and parts[i - 1].lower() not in _GROUPING:
            return parts[i - 1]
        if i + 1 < len(parts):
            return parts[i + 1]
    for root, skip in (
        (("dev",), {"personal", "companies"}),
        (("documents", "ai"), {"companies"}),
    ):
        low = [p.lower() for p in parts]
        for i in range(len(low) - len(root) + 1):
            if tuple(low[i : i + len(root)]) == root:
                rest = parts[i + len(root) :]
                while rest and rest[0].lower() in skip:
                    rest = rest[1:]
                if rest:
                    return rest[0]
    return parts[-1] if parts else None


_SCRATCH_RE = re.compile("^(?:/private)?/tmp/claude-\\d+/([^/]+)/")


def _decode_dash_path(encoded: str) -> str | None:
    toks = [x for x in encoded.split("-")]
    while toks and toks[0] == "":
        toks = toks[1:]
    if not toks:
        return None

    def walk(base: str, i: int) -> str | None:
        if i == len(toks):
            return base
        for j in range(len(toks), i, -1):
            cand = os.path.join(base, "-".join(toks[i:j]))
            try:
                if not os.path.isdir(cand):
                    continue
            except OSError:
                continue
            got = walk(cand, j)
            if got is not None:
                return got
        return None

    return walk(os.sep, 0)


_ASSISTANT_APPS = {"claude", "chatgpt", "copilot"}
_WORKSPACE_TITLE_RE = re.compile("\\(workspace\\)\\s*[—–-]\\s*")


def title_is_a_topic_label(app: str | None, title: str | None) -> bool:
    if (app or "").strip().lower() in _ASSISTANT_APPS:
        return True
    return bool(title and _WORKSPACE_TITLE_RE.search(title.lower()))


class Config:
    def priority(self, client: str | None) -> int:
        order = self.params.get("client_priority") or []
        for rank, entry in enumerate(order):
            if client == entry or (isinstance(entry, list) and client in entry):
                return rank
        return len(order) if client in self.clients else len(order) + 1

    def __init__(self, clients: dict, params: dict):
        self.raw = clients
        self.params = {**DEFAULT_PARAMS, **params}
        self.timezone = clients.get("timezone", "local")
        self.week_start = clients.get("week_start", "monday")
        self.workdays = clients.get("workdays", [0, 1, 2, 3, 4])
        self.unmapped = clients.get("unmapped", UNASSIGNED)
        self.clients = clients.get("clients", {})
        self._paths: list[tuple[str, str]] = []
        for slug, c in self.clients.items():
            for p in c.get("paths", []):
                self._paths.append(
                    (os.path.realpath(os.path.expanduser(p)).lower(), slug)
                )
        self._paths.sort(key=lambda t: len(t[0]), reverse=True)
        self.drive_index: dict[str, list[str]] = {}
        try:
            idx = STATE_DIR / "drive-index.json"
            if idx.exists():
                self.drive_index = json.loads(idx.read_text()).get("clients", {}) or {}
        except (OSError, ValueError):
            self.drive_index = {}
        self._drive_id_owner: dict[str, str] = {}
        for _slug, _ids in self.drive_index.items():
            for _fid in _ids:
                self._drive_id_owner.setdefault(_fid, _slug)

    def display(self, slug: str) -> str:
        return self.clients.get(slug, {}).get("display", slug)

    def short(self, slug: str) -> str:
        return self.clients.get(slug, {}).get("short", slug[:2].upper())

    def bills_to(self, slug: str) -> str | None:
        seen = {slug}
        cur = slug
        while True:
            parent = self.clients.get(cur, {}).get("bills_to")
            if not parent or parent not in self.clients or parent in seen:
                break
            seen.add(parent)
            cur = parent
        if cur == slug:
            return None
        if self.clients.get(cur, {}).get("bills_to") in seen:
            return None
        return cur

    def billing_group(self, slug: str) -> list[str]:
        if self.bills_to(slug):
            return [slug]
        return [slug] + sorted((c for c in self.clients if self.bills_to(c) == slug))

    def is_billable(self, slug: str) -> bool:
        mode = self.clients.get(slug, {}).get("billing", {}).get("mode")
        return mode in ("hourly", "retainer_as_hourly")

    def agent_only_policy(self, slug: str) -> str:
        return self.clients.get(slug, {}).get("policy", {}).get("agent_only", "count")

    def client_for_path(self, path: str | None) -> str | None:
        if not path:
            return None
        cache = self.__dict__.setdefault("_path_client_cache", {})
        if path in cache:
            return cache[path]
        cache[path] = result = self._client_for_path_uncached(path)
        return result

    def _client_for_path_uncached(self, path: str) -> str | None:
        try:
            real = os.path.realpath(os.path.expanduser(path)).lower()
        except (OSError, ValueError):
            return None
        for prefix, slug in self._paths:
            if real == prefix or real.startswith(prefix + os.sep):
                return slug
        got = _SCRATCH_RE.match(os.path.realpath(os.path.expanduser(path)))
        if got:
            project = _decode_dash_path(got.group(1))
            if project:
                try:
                    low = os.path.realpath(project).lower()
                except (OSError, ValueError):
                    low = project.lower()
                for prefix, slug in self._paths:
                    if low == prefix or low.startswith(prefix + os.sep):
                        return slug
        return None

    def client_for_text(self, text: str | None, field: str = "web") -> str | None:
        if not text:
            return None
        low = text.lower()
        for slug, c in self.clients.items():
            rules = c.get(field, {}) or {}
            for kw in rules.get("title_keywords", []):
                if kw.lower() in low:
                    return slug
            for pat in rules.get("url_patterns", []):
                if pat.lower() in low:
                    return slug
        if field == "web":
            for fid in _DRIVE_ID_RE.findall(text):
                slug = self._drive_id_owner.get(fid)
                if slug:
                    return slug
        return None

    def client_for_meeting(
        self, summary: str, attendee_emails: list[str]
    ) -> str | None:
        domains = {e.split("@")[-1].lower() for e in attendee_emails if "@" in e}
        for slug, c in self.clients.items():
            for d in c.get("calendar", {}).get("attendee_domains", []):
                if d.lower() in domains:
                    return slug
        return self.client_for_text(summary, field="calendar")

    def target_for(self, slug: str, on: date) -> dict | None:
        best = None
        for t in self.clients.get(slug, {}).get("targets", []) or []:
            try:
                frm = datetime.strptime(t["from"], "%Y-%m-%d").date()
            except (KeyError, ValueError):
                continue
            if frm <= on and (best is None or frm > best[0]):
                best = (frm, t)
        return best[1] if best else None

    def tags_for(self, slug: str) -> dict:
        return self.clients.get(slug, {}).get("tags", {}) or {}


def load(clients_path: Path | None = None, params_path: Path | None = None) -> Config:
    cp = clients_path or CLIENTS_PATH
    pp = params_path or PARAMS_PATH
    clients = _strip_comments(json.loads(cp.read_text())) if cp.exists() else {}
    params = _strip_comments(json.loads(pp.read_text())) if pp.exists() else {}
    return Config(clients, params)
