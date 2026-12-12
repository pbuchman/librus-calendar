from contextlib import closing
from dataclasses import dataclass, replace
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

from app.config import AppConfig
from app.core import AppStore
from app.google_binding import GoogleBindingState


@dataclass(frozen=True)
class Binding:
    sub: str
    owner_email: str
    calendar_id: str
    generation: str
    access_role: str = 'owner'
    data_owner: str = ''


class GoogleBindingStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'fixture.sqlite3'
        self.binding = Binding('synthetic-sub','calendar-actor@example.test','calendar.synthetic','initial-generation')

    def test_only_empty_paused_dev_can_bind_then_reconnect_by_same_subject_target_and_generation(self):
        with closing(AppStore(self.path, config=AppConfig())) as store:
            gateway = GoogleBindingState(store, Binding, allow_first=True)
            self.assertTrue(gateway.authorize(replace(self.binding,generation=''), None))
            self.assertTrue(gateway.commit(self.binding, None))
            self.assertEqual(store.calendar_id,self.binding.calendar_id)
            self.assertEqual(store._setting('writes_paused'),'true')
            new = replace(self.binding,generation='second-generation')
            self.assertFalse(gateway.commit(replace(new,calendar_id='other'),self.binding))
            self.assertFalse(gateway.commit(replace(new,sub='wrong'),self.binding))
            self.assertFalse(gateway.commit(new,None))
            self.assertTrue(gateway.commit(new,self.binding))
            self.assertFalse(gateway.commit(replace(new,generation='stale'),self.binding))
        with closing(AppStore(self.path, config=AppConfig())) as store:
            self.assertEqual(GoogleBindingState(store,Binding).refresh_store(),new)
            self.assertEqual(store.calendar_id,self.binding.calendar_id)

    def test_attended_scope_rechecked_at_commit_inside_sqlite_transaction(self):
        with closing(AppStore(self.path, config=AppConfig())) as store:
            gateway = GoogleBindingState(store, Binding, allow_first=True)
            observed = []
            def admission():
                observed.append((store.db.in_transaction, store._setting('calendar_binding')))
                return len(observed) == 1
            self.assertFalse(gateway.commit(self.binding, None, admission=admission))
            self.assertEqual(observed, [(True, None), (True, self.binding.calendar_id)])
            self.assertIsNone(gateway.read())
            self.assertIsNone(store._setting('calendar_binding'))

    def test_legacy_same_email_alone_is_not_linkage_and_does_not_replace_calendar(self):
        config = AppConfig(calendar_id=self.binding.calendar_id,calendar_owner=self.binding.owner_email)
        with closing(AppStore(self.path,config=config)) as store:
            self.assertFalse(GoogleBindingState(store,Binding,allow_first=True).commit(self.binding,None))
            gate = GoogleBindingState(store,Binding,predecessor_sub=self.binding.sub)
            self.assertFalse(gate.commit(replace(self.binding,calendar_id='other'),None))
            self.assertTrue(gate.commit(self.binding,None))
            self.assertEqual(store._setting('writes_paused'),'true')

    def test_dev_cannot_rebind_an_existing_decision_when_binding_is_absent(self):
        with closing(AppStore(self.path, config=AppConfig())) as store:
            store.db.execute("INSERT INTO decision_intents VALUES('synthetic', 'message', 'version', '{}', '2030-01-01')")
            store.db.commit()
            self.assertFalse(GoogleBindingState(store,Binding,allow_first=True).commit(self.binding,None))
            self.assertIsNone(store._setting('calendar_binding'))

    def test_worker_lease_prevents_reconnect_in_another_process_until_dispatch_is_done(self):
        from app.sync import sync_lock

        with closing(AppStore(self.path, config=AppConfig())) as store:
            gateway = GoogleBindingState(store, Binding, allow_first=True)
            self.assertTrue(gateway.commit(self.binding, None))
            child_code = """
from pathlib import Path
import sys
from app.config import AppConfig
from app.core import AppStore
from app.google_binding import GoogleBindingState
from app.google_oauth import GoogleBinding
from dataclasses import replace
store = AppStore(Path(sys.argv[1]), config=AppConfig())
gate = GoogleBindingState(store, GoogleBinding)
old = gate.read()
print(gate.commit(replace(old, generation='second-generation'), old))
"""
            cmd = [sys.executable, '-c', child_code, str(self.path)]
            with sync_lock(self.path) as acquired:
                self.assertTrue(acquired)
                self.assertEqual(subprocess.check_output(cmd, text=True, timeout=15).strip(), 'False')
                self.assertEqual(gateway.read(), self.binding)
            self.assertEqual(subprocess.check_output(cmd, text=True, timeout=15).strip(), 'True')
            self.assertEqual(gateway.read().generation, 'second-generation')

    def test_probe_authority_is_per_generation_and_revocation_survives_transient_failure(self):
        with closing(AppStore(self.path, config=AppConfig())) as store:
            gateway = GoogleBindingState(store, Binding, allow_first=True)
            self.assertTrue(gateway.commit(self.binding, None))
            self.assertEqual(gateway.probe_status(self.binding), 'unverified')
            gateway.store_probe(self.binding)
            self.assertEqual(gateway.probe_status(self.binding), 'ready')
            gateway.store_probe(self.binding, 'calendar_permission_denied')
            gateway.store_probe(self.binding, 'calendar_rate_limited')
            self.assertEqual(gateway.probe_status(self.binding), 'reconnect')
            second = replace(self.binding, generation='second-generation')
            self.assertTrue(gateway.commit(second, self.binding))
            gateway.store_probe(self.binding)  # a stale verifier cannot activate a new generation
            self.assertEqual(gateway.probe_status(second), 'unverified')
