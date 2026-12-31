"""Synthetic configuration and helpers shared by offline tests."""
from dataclasses import replace
import re
from xml.etree import ElementTree

from app.config import AppConfig
from legacy_codex_runtime import event_fingerprint as _fingerprint, external_attendees as _attendees

CALENDAR_ID = 'calendar@example.test'
TEST_CONFIG = AppConfig(calendar_id=CALENDAR_ID, calendar_owner=CALENDAR_ID,
    calendar_connector='connector_synthetic', tailscale_owner='owner@example.test',
    allowed_hosts=('school.example.test:8445',))


def secondary_triggers(timer, path):
    """Fictional systemctl show response, deliberately path first."""
    def row(kind, state):
        active = 'inactive' if state == 'dead' else 'active'
        return (f'Unit=librus-calendar-dev-sync.service\nId=librus-calendar-dev-sync.{kind}\n'
                f'LoadState=loaded\nActiveState={active}\nSubState={state}\n')
    return row('path', path) + '\n' + row('timer', timer)


def event_fingerprint(event):
    return _fingerprint(event, owner_email=TEST_CONFIG.calendar_owner)


def external_attendees(event):
    return _attendees(event, owner_email=TEST_CONFIG.calendar_owner)


def calendar_comparison_rows(html):
    """Return labels and displayed values in the order shown in the Calendar comparison."""
    comparison = re.search(r'<dl class="comparison-values">.*?</dl>', html, re.DOTALL)
    if comparison is None:
        return []
    rows = []
    for row in ElementTree.fromstring(comparison.group()):
        values = ''.join(row.find('dd').itertext())
        rows.append((row.findtext('dt'), ' '.join(values.split())))
    return rows


from legacy_codex_runtime import CodexRuntime as _Runtime


class CodexRuntime(_Runtime):
    def __init__(self, config=None):
        values = dict(config or {})
        process = values.pop('run_process', None)
        super().__init__(replace(TEST_CONFIG, **values), run_process=process)
