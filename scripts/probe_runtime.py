"""Exact Calendar binding verification: read-only local state and remote requests."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import threading
from types import SimpleNamespace

from app.instance import build_runtime, load_instance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path)
    args = parser.parse_args()
    db = None
    try:
        instance = load_instance(args.config)
        path = instance.config.state_path.absolute()
        db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
        db.execute('PRAGMA query_only=ON')

        def setting(key):
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            return row[0] if row else None

        store = SimpleNamespace(config=instance.config, db=db, lock=threading.RLock(),
                                calendar_id=instance.config.calendar_id, _setting=setting)
        proof = build_runtime(instance, store, read_only=True).probe()
        ok = proof.get('calendar_id') == store.calendar_id and proof.get('access_role') in ('owner', 'writer')
        print(json.dumps({'status': 'ok' if ok else 'failed', 'calendar_writes': 0}))
        return 0 if ok else 1
    except Exception:
        print(json.dumps({'status': 'failed', 'calendar_writes': 0}))
        return 1
    finally:
        if db is not None:
            db.close()


if __name__ == '__main__':
    raise SystemExit(main())
