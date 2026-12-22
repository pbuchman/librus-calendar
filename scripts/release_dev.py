#!/usr/bin/env python3
"""Upgrade the existing Linux DEV installation from reviewed release inputs."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time


BASE = Path('/opt/librus-calendar-dev')
PREFIX = 'librus-calendar-dev-'
WEB = PREFIX + 'web.service'
WORKER = PREFIX + 'sync.service'
TRIGGERS = (PREFIX + 'sync.timer', PREFIX + 'sync.path')
WEB_SOCKET = '/run/librus-calendar-dev-web/web.sock'
SHA = re.compile(r'[0-9a-f]{40}')
WHEEL = re.compile(r'librus_calendar-[a-zA-Z0-9_.+-]+\.whl')
PIN = re.compile(r'[a-zA-Z0-9_-]+==[a-zA-Z0-9_.!+-]+')
ENV = {'HOME': '/root', 'PATH': '/usr/bin:/bin', 'LANG': 'C', 'PIP_CONFIG_FILE': '/dev/null'}


class ReleaseError(Exception):
    pass


def owned(path, kind):
    info = path.lstat()
    if not kind(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ReleaseError('Unsafe DEV installation path.')


def current_release(base):
    link = base / 'current'
    info = link.lstat()
    if not stat.S_ISLNK(info.st_mode) or info.st_uid != 0:
        raise ReleaseError('DEV current must be a root-owned link.')
    target = link.readlink()
    if target.is_absolute():
        target = target.relative_to(base) if target.is_relative_to(base) else target
    if not SHA.fullmatch(target.name) or target.parent != Path('releases'):
        raise ReleaseError('DEV current must select a full SHA in its release directory.')
    release = base / target
    owned(release, stat.S_ISDIR)
    for folder in ('.venv', '.venv/bin'):
        owned(release / folder, stat.S_ISDIR)
    if not (release / '.venv/bin/python').is_file():
        raise ReleaseError('DEV current has no installed interpreter.')
    return release


@contextmanager
def upgrade_lock(base):
    # All ancestors must be real root-owned directories before any writes.
    for folder in (*reversed(base.parents), base, base / 'releases'):
        owned(folder, stat.S_ISDIR)
    fd = os.open(base / '.release.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'rb'):
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ReleaseError('Unsafe DEV release lock.')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ReleaseError('Another DEV release is running.') from None
        yield


def command(args, *, cwd='/', timeout=90, failure):
    try:
        return subprocess.run(args, cwd=cwd, env=ENV, timeout=timeout, check=True,
                              capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise ReleaseError(failure) from None


def systemctl(*args, timeout=90):
    return command(['/usr/bin/systemctl', '--system', *args], timeout=timeout,
                   failure='DEV systemd operation failed: ' + ' '.join(args[:2]))


def unit(unit_name, *properties):
    # systemd renders an absent Job as an empty property.
    output = systemctl('show', unit_name, '--all', *(f'--property={prop}' for prop in properties))
    values = dict(line.split('=', 1) for line in output.splitlines() if '=' in line)
    if any(prop not in values for prop in properties):
        raise ReleaseError(f'Incomplete DEV unit status for {unit_name}.')
    return values


def preflight(base):
    for name in (WEB, WORKER, *TRIGGERS):
        if unit(name, 'LoadState', 'NeedDaemonReload') != {'LoadState': 'loaded', 'NeedDaemonReload': 'no'}:
            raise ReleaseError(f'DEV unit unavailable or stale: {name}.')
    for name, args in ((WEB, 'app.dev_socket'), (WORKER, 'app.cli sync --scheduled')):
        values = unit(name, 'User', 'WorkingDirectory', 'ExecStart')
        python = base / 'current/.venv/bin/python'
        invocation = f'{{ path={python} ; argv[]={python} -I -B -m {args} ; '
        if (values['User'] != 'librus-dev' or values['WorkingDirectory'] != str(base / 'current')
                or not values['ExecStart'].startswith(invocation)):
            raise ReleaseError(f'Unexpected DEV service configuration: {name}.')
    for name in TRIGGERS:
        if unit(name, 'Unit')['Unit'] != WORKER:
            raise ReleaseError(f'Unexpected DEV trigger target: {name}.')
    if unit(WEB, 'ActiveState')['ActiveState'] != 'active':
        raise ReleaseError('DEV web must be running before an upgrade.')


def copy_input(path, target):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source, target.open('xb') as copy:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ReleaseError('DEV release inputs must be regular files.')
        shutil.copyfileobj(source, copy)
    with target.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def prepare(base, sha, wheel):
    release = base / 'releases' / sha
    marker = release / 'release.sha256'
    with tempfile.TemporaryDirectory(prefix='.inputs-', dir=base) as temporary:
        inputs = Path(temporary)
        copied_wheel = inputs / wheel.name
        lock = inputs / 'requirements.lock'
        fingerprint = f'{copy_input(wheel, copied_wheel)} {copy_input(Path("requirements.lock"), lock)}\n'
        if not all(PIN.fullmatch(line) for line in lock.read_text().splitlines()) or not lock.stat().st_size:
            raise ReleaseError('DEV requirements lock must contain exact package pins.')
        if os.path.lexists(release):
            owned(release, stat.S_ISDIR)
            owned(marker, stat.S_ISREG)
            if marker.read_text() != fingerprint:
                raise ReleaseError('Existing DEV release has different inputs.')
            return release
        release.mkdir(mode=0o755)
        try:
            command([sys.executable, '-I', '-B', '-m', 'venv', release / '.venv'],
                    cwd=inputs, timeout=180, failure='Could not create the DEV virtual environment.')
            python = release / '.venv/bin/python'
            pip = [python, '-I', '-B', '-m', 'pip', '--disable-pip-version-check']
            command([*pip, 'install', '--only-binary=:all:', '--constraint', lock, copied_wheel],
                    cwd=inputs, timeout=600, failure='Could not install the reviewed DEV wheel.')
            command([*pip, 'check'], cwd=inputs, failure='DEV package dependency check failed.')
            probe = ('from pathlib import Path; import sys; import app.dev_socket, app.cli; '
                     'assert Path(app.cli.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())')
            command([python, '-I', '-B', '-c', probe], cwd=inputs, failure='DEV package import check failed.')
            marker.write_text(fingerprint)
            release.chmod(0o555)
        except BaseException:
            shutil.rmtree(release)
            raise
    return release


def switch(base, target):
    with tempfile.TemporaryDirectory(prefix='.current-', dir=base) as staged:
        link = Path(staged) / 'current'
        link.symlink_to(target.relative_to(base))
        link.replace(base / 'current')


def wait_worker(timeout=2730):
    deadline = time.monotonic() + timeout
    while True:
        state = unit(WORKER, 'ActiveState', 'Job')
        if state['ActiveState'] in {'inactive', 'failed'} and state['Job'] in {'', '0'}:
            return
        if time.monotonic() >= deadline:
            raise ReleaseError('DEV worker did not finish during the wait.')
        time.sleep(2)


def web_responds(pid):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(2)
        client.connect(WEB_SOCKET)
        peer = client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('iii'))
        if struct.unpack('iii', peer)[0] != pid:
            return False
        client.sendall(b'GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
        with client.makefile('rb') as response:
            return response.readline(256).split()[:2] == [b'HTTP/1.1', b'403']


def verify_web(base, target, timeout=30):
    if current_release(base) != target:
        raise ReleaseError('DEV current selects a different release.')
    deadline = time.monotonic() + timeout
    while True:
        state = unit(WEB, 'ActiveState', 'MainPID')
        pid = int(state['MainPID'])
        if state['ActiveState'] == 'active' and pid > 0:
            try:
                if Path(f'/proc/{pid}/cwd').readlink() == target and web_responds(pid):
                    return
            except OSError:
                pass  # The worker may still be starting or restarting.
        if time.monotonic() >= deadline:
            raise ReleaseError('DEV web did not answer from the selected release.')
        time.sleep(1)


def trigger_state():
    states = {name: unit(name, 'ActiveState', 'UnitFileState') for name in TRIGGERS}
    if any(state['ActiveState'] not in {'active', 'inactive'} for state in states.values()):
        raise ReleaseError('DEV triggers must be settled before release switching.')
    return states


def restore_triggers(previous):
    for _ in range(2):
        state = trigger_state()
        if state == previous:
            return
        for name in previous:
            if previous[name]['ActiveState'] == 'active' and state[name]['ActiveState'] == 'inactive':
                try:
                    systemctl('start', name)
                except ReleaseError:
                    pass  # The job can still complete; recheck and retry only inactive triggers.
    if trigger_state() != previous:
        raise ReleaseError('Could not restore both DEV trigger states. Inspect their status.')


@contextmanager
def writer_lock(previous):
    # The installed app opens its own lock as the DEV user, never as root.
    user = pwd.getpwnam('librus-dev')
    helper = """
import sys, time
from app.config import load_config
from app.sync import sync_lock
path = load_config('~/.config/librus-calendar-dev/config.json').state_path
for attempt in range(546):
    with sync_lock(path) as acquired:
        if acquired:
            print('locked', flush=True)
            sys.stdin.read()
            break
    time.sleep(5)
"""
    with subprocess.Popen([previous / '.venv/bin/python', '-I', '-B', '-c', helper],
                          cwd=previous, user=user.pw_uid, group=user.pw_gid, extra_groups=[],
                          env={**ENV, 'HOME': user.pw_dir, 'LIBRUS_REQUIRE_CALENDAR_PIN': '1'},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as guard:
        if guard.stdout.readline() != b'locked\n':
            raise ReleaseError('DEV writer lock unavailable.')
        try:
            yield
        finally:
            guard.stdin.close()
        if guard.wait():
            raise ReleaseError('DEV writer lock interrupted.')


def activate(base, previous, target):
    triggers = trigger_state()
    try:
        systemctl('stop', *TRIGGERS)
        if any(state['ActiveState'] != 'inactive' for state in trigger_state().values()):
            raise ReleaseError('DEV synchronization triggers are still active.')
        wait_worker()
        with writer_lock(previous):
            if current_release(base) != previous:
                raise ReleaseError('DEV current changed during the worker wait.')
            if previous != target:
                switch(base, target)
                systemctl('restart', WEB)
            verify_web(base, target)
    except BaseException as error:
        if current_release(base) != previous:
            reason = str(error) if isinstance(error, ReleaseError) else 'DEV activation interrupted.'
            raise ReleaseError(f'{reason} DEV sync triggers remain stopped for inspection.') from None
        restore_triggers(triggers)
        raise
    restore_triggers(triggers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sha')
    parser.add_argument('wheel', type=Path)
    args = parser.parse_args()
    if not SHA.fullmatch(args.sha) or not WHEEL.fullmatch(args.wheel.name):
        parser.error('pass a full lowercase release SHA and the reviewed Librus wheel')
    if sys.platform != 'linux' or os.geteuid() != 0 or not sys.flags.isolated or sys.version_info < (3, 12):
        parser.error('run as root on Linux with Python 3.12+ in isolated mode')
    os.umask(0o022)
    try:
        with upgrade_lock(BASE):
            previous = current_release(BASE)
            preflight(BASE)
            if any(state['ActiveState'] != 'active' for state in trigger_state().values()):
                raise ReleaseError('Routine upgrades require both active DEV sync triggers.')
            target = prepare(BASE, args.sha, args.wheel)
            activate(BASE, previous, target)
    except (OSError, UnicodeError, ReleaseError, KeyboardInterrupt) as error:
        parser.exit(1, f'{error if isinstance(error, ReleaseError) else "DEV release interrupted or failed an input or path check."}\n')
    print(f'DEV release verified: {args.sha}')


if __name__ == '__main__':
    main()
