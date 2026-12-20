"""One-way export via stdin on the installed host. Only selected school records on stdout."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime

from app.core import WARSAW, utcnow
from app.evaluation_history import PAGE, _payload, _time, message_source
from app.evaluation_state import school_year_start
from app.instance import load_instance as load_instance


def emit(kind, **fields):
    print(json.dumps(dict(record=kind, **fields), ensure_ascii=False), flush=True)


def metadata(instance):
    with closing(
        sqlite3.connect(instance.config.state_path.as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA query_only=ON")
        data = dict(
            db.execute("""SELECT key,value FROM settings WHERE key IN
                 ('librus_account_hash','source_learner_context')""")
        )
    learner = json.loads(data["source_learner_context"])
    if not learner.get("id") or not learner.get("class_id"):
        raise ValueError("identity")
    return learner, data["librus_account_hash"]


def dev(instance, choices=False):
    if not instance.is_dev:
        raise ValueError("instance")
    learner, _ = metadata(instance)
    emit("header", learner=learner, observed=utcnow())
    if choices:
        from app.evaluation_choices import migration_report

        with closing(
            sqlite3.connect(instance.config.state_path.as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            for fact in migration_report(db):
                emit("decision", fact=fact)
    else:
        path = instance.directory / "evaluation" / "archive" / "history.sqlite3"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            for observed, raw in db.execute(
                "SELECT observed,payload FROM versions ORDER BY observed,version"
            ):
                source = json.loads(raw)
                if str(source["learner_id"]) != str(learner["id"]):
                    raise ValueError("different learner")
                emit("source", source=_payload(source), observed=observed)
    emit("end")


def inbox(client):
    seen = {}
    total = None
    page = 1
    while True:
        rows, size = client.messages(limit=PAGE, page=page)
        if type(size) is not int or size < 0 or total not in (None, size):
            raise ValueError("changed list")
        total = size
        for row in rows:
            mid = row.get("messageId", row.get("id"))
            if type(mid) not in (int, str) or not str(mid).strip() or str(mid) in seen:
                raise ValueError("invalid page")
            seen[str(mid)] = row
        if len(seen) == total:
            return seen
        if not rows or len(seen) > total:
            raise ValueError("incomplete")
        page += 1


def direct(instance, known, allow_unread):
    from app.librus_client import LibrusClient, load_credentials

    learner, account = metadata(instance)
    cred = load_credentials(instance.config.credentials_path)
    if hashlib.sha256(cred["login"].encode()).hexdigest() != account:
        raise ValueError("account")
    client = LibrusClient(cred["login"], cred["password"])
    now = datetime.now(WARSAW)
    start = school_year_start(now.date())

    def check(profile):
        if any(profile.get(key) != learner[key] for key in ("id", "class_id")):
            raise ValueError("learner")

    check(client.history_learner())
    emit("header", learner=learner, observed=utcnow())
    rows = inbox(client)
    in_scope = unread = retrieved = reused = 0
    for mid, row in rows.items():
        sent = _time(row.get("sendDate"))
        if not sent:
            emit("gap", kind="message", reason="unknown_date", key=mid)
            continue
        in_scope += 1
        if known.get(mid) == row.get("sendDate"):
            reused += 1
            continue
        if not row.get("readDate"):
            unread += 1
            if not allow_unread:
                emit("gap", kind="message", reason="unread", key=mid)
                continue
        try:
            item = client.message(mid)
            if str(item["message_id"]) != mid or _time(item["sent_at"]) != sent:
                raise ValueError("changed")
        except Exception:
            emit("gap", kind="message", reason="unavailable", key=mid)
            continue
        retrieved += 1
        emit(
            "source", source=_payload(message_source(item, learner)), observed=utcnow()
        )
    again = inbox(client)
    if {k: v.get("sendDate") for k, v in rows.items()} != {
        k: v.get("sendDate") for k, v in again.items()
    }:
        raise ValueError("unstable pages")
    changed = sum(
        not r.get("readDate") and bool(again[k].get("readDate"))
        for k, r in rows.items()
    )
    emit(
        "inbox",
        total=len(rows),
        eligible=in_scope,
        fetched=retrieved,
        reused=reused,
        unread_requested=unread if allow_unread else 0,
        observed_read_transitions=changed,
    )
    batch = client.history_sources(
        datetime.combine(start, datetime.min.time(), WARSAW),
        datetime(start.year + 1, 9, 1, tzinfo=WARSAW),
    )
    check(batch["learner"])
    for source in batch["sources"]:
        emit("source", source=_payload(source), observed=utcnow())
    for gap in batch.get("gaps", []):
        emit("gap", kind=gap["kind"], key=gap.get("source_id", ""), reason=gap["code"])
    emit(
        "end",
        coverage=batch.get("coverage", {}),
        school_year=start.isoformat(),
        finished=utcnow(),
    )
