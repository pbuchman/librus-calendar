"""Write once per cohort. Loading never contacts providers or rebuilds missing inputs."""

import json
import os
import tempfile
from datetime import UTC, datetime

from app.core import digest
from app.evaluation_history import _payload, _stamp, _time

from .storage import ROOT, history, import_file, records, signature


def check_root(root):
    if (
        root.is_symlink()
        or not root.is_dir()
        or root.stat().st_uid != os.getuid()
        or root.stat().st_mode & 0o077
    ):
        raise ValueError("unsafe snapshot directory")


def publish(name, data, root=ROOT):
    check_root(root)
    key = digest(data)
    path = root / (name + ".json")
    if path.exists():
        if load(name, root)["id"] != key:
            raise ValueError("snapshot already pinned")
        return key
    with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8") as file:
        json.dump({"id": key, "data": data}, file, sort_keys=True, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
        os.fchmod(file.fileno(), 0o400)
        os.link(file.name, path)
    return key


def load(name, root=ROOT, expected=None):
    check_root(root)
    path = root / (name + ".json")
    if (
        not path.stat().st_nlink == 1
        or not path.is_file()
        or path.is_symlink()
        or path.stat().st_uid != os.getuid()
        or path.stat().st_mode & 0o377
    ):
        raise ValueError("unsafe snapshot")
    snapshot = json.loads(path.read_text())
    if snapshot["id"] != digest(snapshot["data"]) or (
        expected and snapshot["id"] != expected
    ):
        raise ValueError("snapshot changed")
    return snapshot


def freeze_sources(db, root=ROOT):
    path = root / "full.jsonl"
    raw = list(records(path))
    if not raw or raw[-1]["record"] != "end":
        raise ValueError("unfinished")
    cutoff = _stamp(
        _time(raw[-1].get("finished"))
        or datetime.fromtimestamp(path.stat().st_mtime, UTC)
    )
    sources = [_payload(r["source"]) for r in raw if r["record"] == "source"]
    full = {s["id"]: s for s in sources}
    if not full or len(full) != len(sources):
        raise ValueError("invalid source count")
    if (root / "sources.json").exists():
        old = load("sources", root)
        if (
            old["data"]["cutoff"] != cutoff
            or {r["sid"]: r["source"] for r in old["data"]["rows"]} != full
        ):
            raise ValueError("snapshot already pinned")
        return old["id"]
    stats = import_file(db, path, "full")
    if stats["inbox"]["reused"] or stats["inbox"]["fetched"] != stats["counts"].get(
        "message", 0
    ):
        raise ValueError("full fetch required")
    rows = []
    for r in history(db):
        if r["sid"] not in full or r["stub"] or r["observed"] > cutoff:
            continue
        rows.append(r)
    latest = {r["sid"]: r for r in rows}
    for sid, source in full.items():
        row = latest[sid]
        if (
            signature(source) != row["signature"]
            or source["deleted"] != row["source"]["deleted"]
        ):
            raise ValueError("source version mismatch")
        # Preserve evidence of first sight, use the direct text and metadata.
        row.update(source=source, origin="Librus")
    if any(r["visible"] > cutoff for r in rows):
        raise ValueError("future evidence")
    return publish(
        "sources",
        dict(
            format=1,
            cutoff=cutoff,
            started=raw[0]["observed"],
            school_year=raw[-1]["school_year"],
            learner=raw[0]["learner"],
            stats=stats,
            rows=rows,
        ),
        root,
    )
