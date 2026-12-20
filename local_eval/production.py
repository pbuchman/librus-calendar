"""Append to remote.py for an installed, read-only reference extraction."""

import json
import sqlite3
from contextlib import closing
from threading import RLock

from app.core import utcnow
from app.evaluation_reference import managed_reference
from app.google_calendar import GoogleCalendarReader


class ReadSettings:
    def __init__(self, instance, db):
        self.lock = RLock()
        self.db = db
        self.config = instance.config
        self.path = instance.config.state_path

    def _setting(self, key, default=None):
        row = self.db.execute(
            "SELECT value FROM settings WHERE key=?", (key,)
        ).fetchone()
        return row[0] if row else default


def projection(event):
    def moment(field):
        data = event.get(field) or {}
        return data.get("date") or data.get("dateTime")

    return dict(
        id=event["id"],
        title=event.get("summary", ""),
        start=moment("start"),
        end=moment("end"),
        state="cancelled" if event.get("status") == "cancelled" else "active",
        created=event.get("created"),
        updated=event.get("updated"),
    )


def production(instance):
    if instance.is_dev:
        raise ValueError("wrong instance")
    with closing(
        sqlite3.connect(instance.config.state_path.as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        oauth = instance.google(ReadSettings(instance, db))
        binding = oauth.load_active_grant()
        if binding.access_role != "owner":
            raise ValueError("unexpected calendar")
        reader = GoogleCalendarReader(
            binding.calendar_id,
            binding.owner_email,
            oauth.token_supplier(binding),
            required_access_role="owner",
        )
        ref = managed_reference(db, binding.calendar_id, utcnow())
        managed = {
            r[0]
            for r in db.execute(
                "SELECT id FROM events WHERE calendar_id=?", (binding.calendar_id,)
            )
        }
        token = reader._token()
        reader._verify_target(token)
        live = [
            projection(e)
            for e in reader._list(None, token, max_pages=1000)
            if e["id"] in managed
        ]
        operations = [
            dict(r)
            for r in db.execute(
                """SELECT e.id, o.updated_at AS at,
            json_extract(o.payload,'$.action') AS action
            FROM operations o JOIN events e ON e.id=json_extract(o.result,'$.event_id')
            WHERE e.calendar_id=? AND o.status='applied' ORDER BY o.updated_at,o.id""",
                (binding.calendar_id,),
            )
        ]
        if db.total_changes:
            raise ValueError("write")
        print(
            json.dumps(
                dict(
                    operations=operations,
                    reference=ref,
                    google=live,
                    observed=utcnow(),
                    ids=sorted(managed),
                )
            )
        )
