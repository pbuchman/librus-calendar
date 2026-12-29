import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

from app.collection_gaps import GAP_CODES
from app.librus_client import LibrusClient, PocError
from app.sentry_sync import MAX_COUNT, MAX_GAP_REASON_GROUPS, source_facts, sync_facts
from app.source_incidents import classified


PRIVATE = 'fictional-private-source-data'


class SyncFactsTests(unittest.TestCase):
    def test_partial_run_reports_work_done_backlog_and_current_gaps(self):
        result = {
            'status': 'partial', 'run_id': PRIVATE, 'calendar_writes': 2, 'operations_applied': 2,
            'operations_unknown': 1, 'operations_review': 3, 'analyzed': 1, 'fetched': 4,
            'fetch_failures': 1, 'analysis_failures': 0,
            'agenda': {'status': 'applied', 'plan_id': PRIVATE, 'model_calls': 1, 'reused': False},
            'sources': {'status': 'partial', 'collected': 7, 'failures': 1},
            'state': {'operations_unknown': 2, 'operations_pending': 5, 'messages_pending': 1, 'writes_paused': False,
                      'collection': {'open': 8, 'blocking': 3, 'alerting': 1, 'oldest_open_at': PRIVATE}},
        }
        collection = {
            'coverage': {'message': {'complete': 3, 'partial': 1, 'skipped': 1, 'list_complete': True},
                         'announcement': {'complete': 7, 'partial': 1, 'skipped': 0, 'list_complete': False}},
            'gaps': [
                {'kind': 'announcement', 'source_id': PRIVATE, 'code': 'announcement_markup_invalid', 'blocking': True},
                {'kind': 'announcement', 'source_id': PRIVATE, 'code': 'announcement_markup_invalid', 'blocking': False},
                {'kind': 'message', 'source_id': PRIVATE, 'code': 'fetch_failed', 'blocking': True, 'fields': [PRIVATE]},
            ],
            'gap_proofs': [{'kind': 'message', 'source_id': PRIVATE}],
        }
        facts = sync_facts(result, collection, impact={'delivery', 'librus_read', PRIVATE})
        expected = {
            'status': 'partial', 'impact': 'delivery,librus_read', 'calendar_writes': 2,
            'operations_applied': 2, 'operations_unknown_this_run': 1, 'operations_unknown': 2,
            'operations_pending': 5, 'operations_review': 3, 'agenda_status': 'applied', 'agenda_model_calls': 1,
            'agenda_reused': False, 'analysis_failures': 0, 'sources_status': 'partial', 'sources_failures': 1,
            'collection_open': 8, 'collection_blocking': 3, 'collection_alerting': 1,
            'coverage_message_partial': 1, 'coverage_message_list_complete': True,
            'coverage_announcement_skipped': 0, 'coverage_announcement_list_complete': False,
            'gaps_total': 3, 'gaps_blocking': 2, 'gaps_announcement_total': 2, 'gaps_announcement_blocking': 1,
            'gap_announcement_announcement_markup_invalid': 2,
            'gap_blocking_announcement_announcement_markup_invalid': 1,
            'gap_message_fetch_failed': 1, 'gap_blocking_message_fetch_failed': 1,
        }
        self.assertEqual({key: facts[key] for key in expected}, expected)
        self.assertNotIn(PRIVATE, json.dumps(facts))

    def test_source_stage_failure_does_not_inherit_historical_coverage(self):
        coverage = {'complete': 3, 'partial': 0, 'skipped': 0, 'list_complete': True}
        result = {'status': 'failed', 'state': {'collection': {'open': 1, 'coverage': {'message': coverage}}}}
        facts = sync_facts(result, impact={'librus_login'})
        self.assertEqual(facts, {'status': 'failed', 'impact': 'librus_login', 'collection_open': 1})

    def test_coverage_falls_back_to_current_sources_result(self):
        item = {'complete': 4, 'partial': 1, 'skipped': 0, 'list_complete': True}
        result = {'status': 'partial', 'sources': {'coverage': {'school_event': item}}}
        collection = {'coverage': {'school_event': {**item, 'complete': 3}, 'announcement': item}}
        self.assertEqual(sync_facts(result)['coverage_school_event_complete'], 4)
        facts = sync_facts(result, collection)
        self.assertEqual(facts['coverage_school_event_complete'], 3)
        self.assertEqual(facts['coverage_announcement_complete'], 4)

    def test_facts_limit_gap_reasons_and_reject_unbounded_values(self):
        nonblocking_reasons = sorted(GAP_CODES - {'source_collection_failed'})[:MAX_GAP_REASON_GROUPS + 2]
        gaps = [dict(kind='message', source_id=PRIVATE, code=reason, blocking=False) for reason in nonblocking_reasons]
        gaps.extend([dict(kind='message', code=PRIVATE, blocking=True), dict(kind=PRIVATE, code='fetch_failed')])
        facts = sync_facts({'status': PRIVATE, 'calendar_writes': MAX_COUNT + 1, 'fetch_failures': True,
                            'changed': -1, 'agenda': {'status': PRIVATE}, 'state': {'writes_paused': PRIVATE}},
                           {'gaps': gaps}, impact=[PRIVATE, {}, 5])
        self.assertEqual(facts['status'], 'unknown')
        self.assertEqual(facts['impact'], 'none')
        self.assertEqual(facts['gaps_total'], len(nonblocking_reasons) + 1)
        self.assertEqual(facts['gaps_blocking'], 1)
        self.assertEqual(facts['gap_blocking_message_source_collection_failed'], 1)
        self.assertEqual(facts['gap_reason_groups_omitted'], 3)
        self.assertEqual(sum(key.startswith('gap_blocking_') for key in facts), MAX_GAP_REASON_GROUPS)
        self.assertFalse({'calendar_writes', 'fetch_failures', 'changed', 'writes_paused', 'agenda_status'} & facts.keys())
        self.assertNotIn(PRIVATE, json.dumps(facts))


class SourceFactsTests(unittest.TestCase):
    def test_real_login_failure_projects_the_classified_reason(self):
        with patch('requests.Session') as session:
            session.return_value.request.return_value = SimpleNamespace(
                headers={}, status_code=200, raise_for_status=lambda: None, content=b'')
            with self.assertRaises(PocError) as raised:
                LibrusClient(PRIVATE, PRIVATE)
        self.assertEqual(source_facts(raised.exception),
                         {'reason': 'login_redirect_missing', 'login_operation': 'login_entry'})

    def test_network_and_http_failures_only_keep_bounded_diagnostics(self):
        for error, expected in (
            (requests.Timeout(PRIVATE), {'reason': 'timeout', 'transport_cause': 'timeout'}),
            (requests.ConnectionError(PRIVATE), {'reason': 'connection_failure', 'transport_cause': 'connection_other'}),
            (requests.HTTPError(PRIVATE, response=SimpleNamespace(status_code=503, content=PRIVATE)),
             {'reason': 'http_failure', 'http_status': 503}),
            (requests.HTTPError(PRIVATE, response=SimpleNamespace(status_code=600)), {'reason': 'http_failure'}),
            (ValueError(PRIVATE), {'reason': 'unexpected_failure'}),
            (classified(ValueError(PRIVATE), PRIVATE, http_status=PRIVATE), {'reason': 'unexpected_failure'}),
        ):
            with self.subTest(error=type(error).__name__, expected=expected):
                self.assertEqual(source_facts(error), expected)
