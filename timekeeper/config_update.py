from __future__ import annotations
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable
from .config import CLIENTS_PATH


class ConfigUpdateError(ValueError):
    pass


SLUG_RE = re.compile("^[a-z][a-z0-9-]*$")
DOMAIN_RE = re.compile("^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$")
DATE_RE = re.compile("^\\d{4}-\\d{2}-\\d{2}$")
TARGET_KINDS = {"cap", "commitment"}
BILLING_MODES = {"hourly", "retainer_as_hourly", "internal", "none"}
AGENT_ONLY_POLICIES = {"review", "count_flagged", "count", "never"}


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _clean_text(
    value: str | None, label: str, *, required: bool = False, limit: int = 500
) -> str | None:
    if value is None:
        if required:
            raise ConfigUpdateError(f"{label} is required")
        return None
    value = value.strip()
    if not value:
        if required:
            raise ConfigUpdateError(f"{label} must not be empty")
        return None
    if len(value) > limit or any((ord(ch) < 32 and ch not in "\t" for ch in value)):
        raise ConfigUpdateError(f"{label} is invalid")
    return value


def _strings(values: Iterable[str] | None, label: str) -> list[str]:
    out: list[str] = []
    for value in values or ():
        cleaned = _clean_text(value, label, required=True)
        assert cleaned is not None
        if cleaned not in out:
            out.append(cleaned)
    return out


def _normalize_hours(hours: float | int) -> float | int:
    if isinstance(hours, bool) or not isinstance(hours, (int, float)):
        raise ConfigUpdateError("hours must be a finite positive number")
    value = float(hours)
    if not math.isfinite(value) or value <= 0:
        raise ConfigUpdateError("hours must be a finite positive number")
    return int(value) if value.is_integer() else value


def _parse_date(value: str, label: str = "effective date") -> str:
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise ConfigUpdateError(f"{label} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as exc:
        raise ConfigUpdateError(f"{label} must be YYYY-MM-DD") from exc


def _normalized_path(path: str) -> str:
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        raise ConfigUpdateError(
            f"project path must be absolute or start with ~/: {path!r}"
        )
    return os.path.realpath(expanded).lower()


def _matcher_values(client: dict) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for path in client.get("paths", []) or []:
        rows.append(("path", _normalized_path(path)))
    calendar = client.get("calendar", {})
    if not isinstance(calendar, dict):
        raise ConfigUpdateError("project calendar must be an object, not null")
    for domain in calendar.get("attendee_domains", []) or []:
        rows.append(("attendee_domain", domain.lower()))
    for title in calendar.get("title_keywords", []) or []:
        rows.append(("calendar_title", title.lower()))
    for pattern in calendar.get("url_patterns", []) or []:
        rows.append(("calendar_url_pattern", pattern.lower()))
    web = client.get("web", {})
    if not isinstance(web, dict):
        raise ConfigUpdateError("project web must be an object, not null")
    for title in web.get("title_keywords", []) or []:
        rows.append(("web_title", title.lower()))
    for pattern in web.get("url_patterns", []) or []:
        rows.append(("url_pattern", pattern.lower()))
    return rows


def _validate_list(value, label: str) -> None:
    if not isinstance(value, list) or any(
        (not isinstance(v, str) or not v or v != v.strip() for v in value)
    ):
        raise ConfigUpdateError(f"{label} must be a list of non-empty strings")


def validate_document(doc: dict) -> None:
    if not isinstance(doc, dict) or not isinstance(doc.get("clients"), dict):
        raise ConfigUpdateError("clients.json must contain a clients object")
    exact_owners: dict[tuple[str, str], str] = {}
    identifier_owners: dict[str, tuple[str, str]] = {}
    calendar_text: list[tuple[str, str, str]] = []
    web_text: list[tuple[str, str, str]] = []
    for slug, client in doc["clients"].items():
        if (
            not isinstance(slug, str)
            or slug == "unassigned"
            or not SLUG_RE.fullmatch(slug)
        ):
            raise ConfigUpdateError(f"invalid project slug: {slug!r}")
        if not isinstance(client, dict):
            raise ConfigUpdateError(f"project {slug!r} must be an object")
        display_raw = client.get("display")
        display = _clean_text(display_raw, f"{slug}.display", required=True)
        if display != display_raw:
            raise ConfigUpdateError(
                f"{slug}.display must not have surrounding whitespace"
            )
        short_raw = client.get("short")
        short = None
        if short_raw is not None:
            short = _clean_text(short_raw, f"{slug}.short", required=True, limit=12)
            if short != short_raw:
                raise ConfigUpdateError(
                    f"{slug}.short must not have surrounding whitespace"
                )
        identifiers = (("slug", slug), ("display", display), ("short", short))
        for field, value in identifiers:
            if value is None:
                continue
            identity = value.lower()
            previous = identifier_owners.get(identity)
            if previous and previous[0] != slug:
                raise ConfigUpdateError(
                    f"project identifier collision: {field} {value!r} for {slug!r} conflicts with {previous[1]} for {previous[0]!r}"
                )
            identifier_owners[identity] = (slug, field)
        billing = client.get("billing")
        if not isinstance(billing, dict) or billing.get("mode") not in BILLING_MODES:
            raise ConfigUpdateError(f"{slug}.billing.mode is invalid")
        policy = client.get("policy")
        if (
            not isinstance(policy, dict)
            or policy.get("agent_only") not in AGENT_ONLY_POLICIES
        ):
            raise ConfigUpdateError(f"{slug}.policy.agent_only is invalid")
        for field in ("paths",):
            _validate_list(client.get(field, []), f"{slug}.{field}")
        for group in ("calendar", "web"):
            rules = client.get(group, {})
            if not isinstance(rules, dict):
                raise ConfigUpdateError(f"{slug}.{group} must be an object, not null")
            fields = (
                ("attendee_domains", "title_keywords", "url_patterns")
                if group == "calendar"
                else ("title_keywords", "url_patterns")
            )
            for field in fields:
                _validate_list(rules.get(field, []), f"{slug}.{group}.{field}")
        for domain in client.get("calendar", {}).get("attendee_domains", []) or []:
            if not DOMAIN_RE.fullmatch(domain.lower()):
                raise ConfigUpdateError(
                    f"{slug} has invalid attendee domain {domain!r}"
                )
        targets = client.get("targets")
        if not isinstance(targets, list):
            raise ConfigUpdateError(f"{slug}.targets must be a list")
        dates: dict[str, tuple[float | int, str]] = {}
        for target in targets:
            if not isinstance(target, dict):
                raise ConfigUpdateError(f"{slug} target must be an object")
            when = _parse_date(target.get("from"), f"{slug} target date")
            raw_hours = target.get("hours_per_week")
            hours = None if raw_hours is None else _normalize_hours(raw_hours)
            kind = target.get("kind")
            if kind not in TARGET_KINDS:
                raise ConfigUpdateError(f"{slug} target kind must be cap or commitment")
            signature = (hours, kind)
            if when in dates and dates[when] != signature:
                raise ConfigUpdateError(f"{slug} has conflicting targets on {when}")
            dates[when] = signature
        for kind, value in _matcher_values(client):
            if kind in ("path", "attendee_domain"):
                key = (kind, value)
                previous = exact_owners.get(key)
                if previous and previous != slug:
                    raise ConfigUpdateError(
                        f"matcher collision: {kind} {value!r} belongs to both {previous!r} and {slug!r}"
                    )
                exact_owners[key] = slug
            elif kind in ("calendar_title", "calendar_url_pattern"):
                calendar_text.append((value, slug, kind))
            elif kind in ("web_title", "url_pattern"):
                web_text.append((value, slug, kind))
    for namespace, rows in (("calendar", calendar_text), ("web", web_text)):
        for index, (value, slug, kind) in enumerate(rows):
            for other, other_slug, other_kind in rows[:index]:
                if slug == other_slug:
                    continue
                if value in other or other in value:
                    raise ConfigUpdateError(
                        f"ambiguous {namespace} substring match: {kind} {value!r} for {slug!r} overlaps {other_kind} {other!r} for {other_slug!r}"
                    )


def _paths(
    clients_path: Path,
    receipt_path: Path | None,
    lock_path: Path | None,
    backup_dir: Path | None,
) -> tuple[Path, Path, Path]:
    return (
        receipt_path or clients_path.with_name("config-changes.jsonl"),
        lock_path or clients_path.with_name("clients.json.lock"),
        backup_dir or clients_path.parent,
    )


@contextmanager
def _exclusive_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 384)
    with os.fdopen(fd, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _backup(raw: bytes, clients_path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = backup_dir / f"{clients_path.name}.bak-{stamp}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 384)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        shutil.copymode(clients_path, path)
    except OSError:
        pass
    return path


def _atomic_write(path: Path, raw: bytes) -> None:
    mode = path.stat().st_mode & 511
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _append_receipt(path: Path, receipt: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 384)
    os.fchmod(fd, 384)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(receipt, separators=(",", ":"), sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _result(
    operation: str,
    slug: str,
    changed: bool,
    *,
    backup: Path | None = None,
    receipt_path: Path | None = None,
    **extra,
) -> dict:
    out = {
        "status": "changed" if changed else "noop",
        "operation": operation,
        "slug": slug,
        "backup": str(backup) if backup else None,
        "receipt": str(receipt_path) if changed and receipt_path else None,
    }
    out.update(extra)
    return out


def _commit(
    doc: dict,
    old_raw: bytes,
    *,
    clients_path: Path,
    backup_dir: Path,
    receipt_path: Path,
    operation: str,
    slug: str,
    source: str,
    session: str | None,
    fields_changed: list[str],
    receipt_extra: dict | None = None,
) -> dict:
    validate_document(doc)
    clean_source = _clean_text(source, "source", required=True, limit=100)
    clean_session = _clean_text(session, "session", limit=200)
    new_raw = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode()
    if new_raw == old_raw:
        return _result(operation, slug, False)
    backup = _backup(old_raw, clients_path, backup_dir)
    receipt = {
        "t": datetime.now(timezone.utc).isoformat(),
        "operation": operation,
        "slug": slug,
        "source": clean_source,
        "session": clean_session,
        "before_sha256": _sha(old_raw),
        "after_sha256": _sha(new_raw),
        "backup": backup.name,
        "fields_changed": sorted(set(fields_changed)),
    }
    if receipt_extra:
        receipt.update(receipt_extra)
    receipt_existed = receipt_path.exists()
    receipt_size = receipt_path.stat().st_size if receipt_existed else 0
    if clients_path.read_bytes() != old_raw:
        raise ConfigUpdateError(
            "clients.json changed during update; external edit preserved, retry"
        )
    try:
        _atomic_write(clients_path, new_raw)
    except Exception as write_error:
        rollback_error = None
        try:
            current_raw = clients_path.read_bytes()
        except Exception as exc:
            current_raw = None
            rollback_error = exc
        if current_raw != old_raw:
            try:
                _atomic_write(clients_path, old_raw)
                rollback_error = None
            except Exception as exc:
                rollback_error = exc
        detail = f"config write failed; original restored: {write_error}"
        if rollback_error:
            detail = f"config write failed and rollback could not be verified: {write_error}; rollback: {rollback_error}"
        raise ConfigUpdateError(detail) from write_error
    try:
        _append_receipt(receipt_path, receipt)
    except Exception as receipt_error:
        cleanup_errors = []
        try:
            _atomic_write(clients_path, old_raw)
        except Exception as exc:
            cleanup_errors.append(f"config rollback failed: {exc}")
        try:
            if receipt_path.exists():
                if receipt_existed:
                    with open(receipt_path, "r+b") as handle:
                        handle.truncate(receipt_size)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.chmod(receipt_path, 384)
                else:
                    receipt_path.unlink()
        except Exception as exc:
            cleanup_errors.append(f"receipt rollback failed: {exc}")
        detail = f"receipt write failed; config rolled back: {receipt_error}"
        if cleanup_errors:
            detail += "; " + "; ".join(cleanup_errors)
        raise ConfigUpdateError(detail) from receipt_error
    return _result(
        operation,
        slug,
        True,
        backup=backup,
        receipt_path=receipt_path,
        before_sha256=receipt["before_sha256"],
        after_sha256=receipt["after_sha256"],
    )


def configure_project(
    slug: str,
    display: str,
    *,
    paths: Iterable[str] = (),
    attendee_domains: Iterable[str] = (),
    calendar_titles: Iterable[str] = (),
    web_titles: Iterable[str] = (),
    url_patterns: Iterable[str] = (),
    short: str | None = None,
    source: str = "conversation",
    session: str | None = None,
    clients_path: Path = CLIENTS_PATH,
    receipt_path: Path | None = None,
    lock_path: Path | None = None,
    backup_dir: Path | None = None,
) -> dict:
    if not SLUG_RE.fullmatch(slug or ""):
        raise ConfigUpdateError("slug must match [a-z][a-z0-9-]*")
    display = _clean_text(display, "display", required=True, limit=120) or ""
    short = _clean_text(short, "short", limit=12)
    supplied = {
        "paths": _strings(paths, "path"),
        "attendee_domains": [
            v.lower() for v in _strings(attendee_domains, "attendee domain")
        ],
        "calendar_titles": _strings(calendar_titles, "calendar title keyword"),
        "web_titles": _strings(web_titles, "web title keyword"),
        "url_patterns": _strings(url_patterns, "URL pattern"),
    }
    clients_path = Path(clients_path)
    receipt_path, lock_path, backup_dir = _paths(
        clients_path, receipt_path, lock_path, backup_dir
    )
    with _exclusive_lock(lock_path):
        old_raw = clients_path.read_bytes()
        try:
            doc = json.loads(old_raw)
        except json.JSONDecodeError as exc:
            raise ConfigUpdateError(f"invalid JSON in {clients_path}: {exc}") from exc
        validate_document(doc)
        clients = doc["clients"]
        is_new = slug not in clients
        if is_new:
            clients[slug] = {
                "display": display,
                "billing": {"mode": "none"},
                "targets": [],
                "paths": [],
                "calendar": {
                    "attendee_domains": [],
                    "title_keywords": [],
                    "url_patterns": [],
                },
                "web": {"title_keywords": [], "url_patterns": []},
                "tags": {"default": "unspecified", "allowed": ["unspecified"]},
                "policy": {"agent_only": "count_flagged"},
            }
        client = clients[slug]
        fields = []
        if client.get("display") != display:
            client["display"] = display
            fields.append("display")
        if short is not None and client.get("short") != short:
            client["short"] = short
            fields.append("short")
        destinations = (
            ("paths", client.setdefault("paths", []), supplied["paths"]),
            (
                "calendar.attendee_domains",
                client.setdefault("calendar", {}).setdefault("attendee_domains", []),
                supplied["attendee_domains"],
            ),
            (
                "calendar.title_keywords",
                client.setdefault("calendar", {}).setdefault("title_keywords", []),
                supplied["calendar_titles"],
            ),
            (
                "web.title_keywords",
                client.setdefault("web", {}).setdefault("title_keywords", []),
                supplied["web_titles"],
            ),
            (
                "web.url_patterns",
                client.setdefault("web", {}).setdefault("url_patterns", []),
                supplied["url_patterns"],
            ),
        )

        def matcher_identity(field: str, value: str) -> str:
            if field == "paths":
                return _normalized_path(value)
            return value.lower()

        for field, current, additions in destinations:
            identities = {matcher_identity(field, value) for value in current}
            for value in additions:
                identity = matcher_identity(field, value)
                if identity not in identities:
                    current.append(value)
                    identities.add(identity)
                    if field not in fields:
                        fields.append(field)
        if is_new:
            fields.extend(["billing.mode", "targets", "policy.agent_only"])
        if not fields:
            return _result("configure_project", slug, False)
        return _commit(
            doc,
            old_raw,
            clients_path=clients_path,
            backup_dir=backup_dir,
            receipt_path=receipt_path,
            operation="configure_project",
            slug=slug,
            source=source,
            session=session,
            fields_changed=fields,
        )


def configure_target(
    slug: str,
    effective_from: str,
    hours: float | int | None,
    kind: str | None,
    *,
    end: bool = False,
    note: str | None = None,
    source: str = "conversation",
    session: str | None = None,
    clients_path: Path = CLIENTS_PATH,
    receipt_path: Path | None = None,
    lock_path: Path | None = None,
    backup_dir: Path | None = None,
) -> dict:
    if not SLUG_RE.fullmatch(slug or ""):
        raise ConfigUpdateError("slug must match [a-z][a-z0-9-]*")
    effective_from = _parse_date(effective_from)
    if end:
        if hours is not None:
            raise ConfigUpdateError("--end cannot be combined with hours")
        hours = None
    else:
        hours = _normalize_hours(hours)
        if kind not in TARGET_KINDS:
            raise ConfigUpdateError("kind must be cap or commitment")
    note = _clean_text(note, "note", limit=2000)
    clients_path = Path(clients_path)
    receipt_path, lock_path, backup_dir = _paths(
        clients_path, receipt_path, lock_path, backup_dir
    )
    with _exclusive_lock(lock_path):
        old_raw = clients_path.read_bytes()
        try:
            doc = json.loads(old_raw)
        except json.JSONDecodeError as exc:
            raise ConfigUpdateError(f"invalid JSON in {clients_path}: {exc}") from exc
        validate_document(doc)
        client = doc["clients"].get(slug)
        if client is None:
            raise ConfigUpdateError(
                f"unknown project {slug!r}; configure the project first"
            )
        targets = client["targets"]
        if end:
            prior = [t for t in targets if t.get("from", "") < effective_from]
            if kind is None:
                kind = (
                    max(prior, key=lambda t: t["from"]).get("kind")
                    if prior
                    else "commitment"
                )
            if kind not in TARGET_KINDS:
                raise ConfigUpdateError("kind must be cap or commitment")
            if not any(
                (
                    t.get("from", "") <= effective_from
                    and t.get("hours_per_week") is not None
                    for t in targets
                )
            ):
                raise ConfigUpdateError(
                    f"{slug} has no active target on {effective_from} to end"
                )
        for existing in targets:
            if existing.get("from") != effective_from:
                continue
            if end:
                if existing.get("ended") is True:
                    return _result(
                        "configure_target",
                        slug,
                        False,
                        effective_from=effective_from,
                        ended=True,
                    )
                raise ConfigUpdateError(
                    f"{slug} already has a different target on {effective_from}; same-date conflicts require human review"
                )
            existing_hours = existing.get("hours_per_week")
            if (
                existing_hours is not None
                and _normalize_hours(existing_hours) == hours
                and (existing.get("kind") == kind)
            ):
                return _result(
                    "configure_target",
                    slug,
                    False,
                    effective_from=effective_from,
                    hours_per_week=hours,
                    kind=kind,
                )
            raise ConfigUpdateError(
                f"{slug} already has a different target on {effective_from}; same-date conflicts require human review"
            )
        target = {"from": effective_from, "hours_per_week": hours, "kind": kind}
        if end:
            target["ended"] = True
        if note:
            target["note"] = note
        targets.append(target)
        targets.sort(key=lambda row: row["from"])
        return _commit(
            doc,
            old_raw,
            clients_path=clients_path,
            backup_dir=backup_dir,
            receipt_path=receipt_path,
            operation="configure_target",
            slug=slug,
            source=source,
            session=session,
            fields_changed=["targets"],
            receipt_extra={
                "effective_from": effective_from,
                "hours_per_week": hours,
                "kind": kind,
                **({"ended": True} if end else {}),
            },
        )
