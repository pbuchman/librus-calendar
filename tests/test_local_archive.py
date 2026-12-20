import tempfile
import unittest
from pathlib import Path

from local_eval.storage import connect, ingest


class LocalArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = connect(Path(tmp.name))
        self.addCleanup(self.db.close)
        self.row = dict(
            kind="message",
            upstream_id="1",
            learner_id="kid",
            title="Title",
            text="A",
            published_at="2026-09-10T09:00:00+02:00",
            metadata={},
        )

    def test_resume_and_versions(self):
        db = self.db
        stamp = "2026-12-10T18:00:00+01:00"
        ingest(db, self.row, stamp, "direct")
        ingest(db, self.row, stamp, "direct")
        ingest(db, dict(self.row, text="B"), "2026-12-11T12:00:00+01:00", "direct")
        rows = db.execute("select * from versions order by version").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["visible"][:16], "2026-09-10T07:00")
        self.assertEqual(rows[0]["precision"], "reconstructed")
        self.assertEqual(rows[1]["visible"][:16], "2026-12-11T11:00")

    def test_publication_not_event(self):
        for kind in ("announcement", "school_event", "substitution"):
            row = dict(
                self.row,
                kind=kind,
                published_at=None,
                metadata={"event_start": "2026-10-12"},
            )
            ingest(self.db, row, "2026-12-10T11:00:00+01:00", "direct")
        self.assertEqual(
            self.db.execute(
                "select count(*) from versions where precision='observed'"
            ).fetchone()[0],
            3,
        )

    def test_end_of_local_day_and_no_backdated_deletion(self):
        row = dict(self.row, kind="announcement", published_at="2026-09-10")
        ingest(self.db, row, "2026-09-12T10:00:00Z", "full")
        ingest(self.db, dict(row, deleted=True), "2026-09-13T10:00:00Z", "full")
        a, b = self.db.execute("select * from versions order by version")
        self.assertTrue(a["visible"].startswith("2026-09-10T21:59:59.999999"))
        self.assertEqual(b["visible"], b["observed"])

    def test_frozen_cannot_be_replaced_or_changed(self):
        from local_eval.frozen import load, publish

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            key = publish("sources", {"n": 1}, root)
            self.assertEqual(key, publish("sources", {"n": 1}, root))
            with self.assertRaises(ValueError):
                publish("sources", {"n": 2}, root)
            file = root / "sources.json"
            file.chmod(0o600)
            file.write_text(file.read_text().replace('"n": 1', '"n": 2'))
            file.chmod(0o400)
            with self.assertRaises(ValueError):
                load("sources", root)
