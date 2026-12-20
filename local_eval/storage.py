"""Private, offline archive. The live application never opens this database."""

import json
import os
import sqlite3
from pathlib import Path

from app.core import WARSAW, digest
from app.evaluation_history import _payload, _stamp, _time

ROOT = Path.home() / ".local/state/librus-calendar/local-evaluation"
SCHEMA = """
CREATE TABLE IF NOT EXISTS versions (
 sid TEXT, version INTEGER, kind TEXT, signature TEXT, observed TEXT, visible TEXT,
 precision TEXT, payload TEXT, origin TEXT, PRIMARY KEY(sid,version));
CREATE TABLE IF NOT EXISTS imports (
 id INTEGER PRIMARY KEY, source TEXT, stamp TEXT, fingerprint TEXT UNIQUE, summary TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS receipts (
 sid TEXT, observed TEXT, origin TEXT, signature TEXT, PRIMARY KEY(sid,observed,origin,signature));
"""


def connect(root=ROOT, *, readonly=False):
    os.umask(0o077)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = root / "local.sqlite3"
    for path in (root, file):
        if path.is_symlink() or (
            path.exists()
            and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077)
        ):
            raise ValueError("unsafe local archive")
    db = sqlite3.connect(file.as_uri() + ("?mode=ro" if readonly else ""), uri=True)
    db.row_factory = sqlite3.Row
    if readonly:
        db.execute("PRAGMA query_only=ON")
    else:
        db.executescript(SCHEMA)
    return db


def signature(src):
    meta = src["metadata"]
    if src["kind"] == "message":
        row = dict(
            id=str(src["upstream_id"]),
            subject=src["title"],
            sender=src["sender"],
            sent_at=src["published_at"],
            text=src["text"],
            attachment_count=meta.get("attachment_count", 0),
        )
        if meta.get("partial_fields"):
            row["partial_fields"] = sorted(set(meta["partial_fields"]))
        return digest(row)
    ignored = {
        "window_start",
        "window_end",
        "fetched_at",
        "page",
        "last_confirmed",
        "visible_text_changed",
        "partial_text_changed",
    }
    return digest(
        dict(src, metadata={k: v for k, v in meta.items() if k not in ignored})
    )


def ingest(db, source, stamp, origin):
    src = _payload(source)
    sid = src["id"]
    hashed = signature(src)
    observed = _time(stamp)
    when = _stamp(observed)
    if not db.execute(
        "INSERT OR IGNORE INTO receipts VALUES(?,?,?,?)", (sid, when, origin, hashed)
    ).rowcount:
        return
    prev = db.execute(
        "SELECT * FROM versions WHERE sid=? ORDER BY version DESC LIMIT 1", (sid,)
    ).fetchone()
    if (
        prev
        and prev["signature"] == hashed
        and json.loads(prev["payload"])["deleted"] == src["deleted"]
    ):
        return
    if prev and when < prev["observed"]:
        raise ValueError("out of order version")
    date = src.get("updated_at") or src.get("published_at")
    if date and src["metadata"].get("publication_precision") == "date":
        date = str(date)[:10]
    published = _time(date)
    visible, precision = when, "observed"
    if not prev and not src["deleted"] and published and _stamp(published) <= when:
        visible, precision = _stamp(published), "reconstructed"
    version = prev["version"] + 1 if prev else 1
    db.execute(
        "INSERT INTO versions VALUES(?,?,?,?,?,?,?,?,?)",
        (
            sid,
            version,
            src["kind"],
            hashed,
            when,
            visible,
            precision,
            json.dumps(src, ensure_ascii=False),
            origin,
        ),
    )


def records(path):
    with path.open() as f:
        for line in f:
            yield json.loads(line)


def import_file(db, path, origin):
    rows = list(records(path))
    if not rows or rows[0]["record"] != "header" or rows[-1]["record"] != "end":
        raise ValueError("incomplete export")
    learner = rows[0]["learner"]
    if not learner.get("id") or not learner.get("class_id"):
        raise ValueError("learner missing")
    stats = {"gaps": [], "counts": {}, "coverage": rows[-1].get("coverage", {})}
    with db:
        db.execute(
            "INSERT OR IGNORE INTO settings VALUES('learner',?)", (json.dumps(learner),)
        )
        saved = json.loads(
            db.execute("SELECT value FROM settings WHERE key='learner'").fetchone()[0]
        )
        if any(learner[k] != saved[k] for k in ("id", "class_id")):
            raise ValueError("different learner")
        for r in rows[1:-1]:
            if r["record"] == "gap":
                stats["gaps"].append(r)
            elif r["record"] == "inbox":
                stats["inbox"] = r
            elif r["record"] == "source":
                s = r["source"]
                if str(s["learner_id"]) != str(learner["id"]):
                    raise ValueError("source learner")
                stats["counts"][s["kind"]] = stats["counts"].get(s["kind"], 0) + 1
                ingest(db, s, r["observed"], origin)
            else:
                raise ValueError("bad record")
        db.execute(
            "INSERT OR IGNORE INTO imports(source,stamp,fingerprint,summary) VALUES(?,?,?,?)",
            (origin, rows[0]["observed"], digest(rows), json.dumps(stats)),
        )
    return stats


def history(db):
    """Distinguish empty DEV placeholders from genuine observed content changes."""
    rows = []
    for row in db.execute("SELECT * FROM versions ORDER BY sid,version"):
        r = dict(row)
        s = r["source"] = json.loads(r.pop("payload"))
        r["key"] = digest(r["sid"])
        r["stub"] = r["kind"] == "message" and not any(
            s[k] for k in ("title", "sender", "text", "metadata", "deleted")
        )
        if (
            rows
            and rows[-1]["sid"] == r["sid"]
            and rows[-1]["stub"]
            and rows[-1]["version"] == 1
            and not s["deleted"]
            and s["published_at"] == rows[-1]["source"]["published_at"]
        ):
            r.update(
                visible=rows[-1]["visible"],
                precision=rows[-1]["precision"],
                recovered=True,
            )
        rows.append(r)
    return sorted(rows, key=lambda r: (r["visible"], r["sid"], r["version"]))


def local(value):
    return _time(value).astimezone(WARSAW)


def day(row):
    return local(row["visible"]).date().isoformat()
