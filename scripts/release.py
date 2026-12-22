#!/usr/bin/env python3
"""Upgrade existing Linux installations from the reviewed checkout at origin/main."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import ci_artifact, deploy


def github(path):
    account = ['--hostname', 'github.com', '--user', 'pbuchman']
    subprocess.run(['gh', 'auth', 'switch', *account], check=True, stdout=subprocess.DEVNULL)
    token = subprocess.check_output(['gh', 'auth', 'token', *account], text=True).strip()
    env = dict(os.environ, GH_TOKEN=token, GH_HOST='github.com')
    if not token or subprocess.check_output(
            ['gh', 'api', 'user', '--jq', '.login'], env=env, text=True).strip() != 'pbuchman':
        raise deploy.DeploymentError('Unexpected GitHub account.')
    return subprocess.check_output(['gh', 'api', f'repos/{ci_artifact.REPO}/actions/{path}'], env=env)


def production(sha, wheel):
    home = Path.home()
    destination = deploy.release_path(home, sha)
    deploy.safe_path(destination)
    if not destination.exists():
        deploy.install_wheel(deploy.ROOT, destination, wheel, sha)
    release = deploy.validate_release(home, sha)
    if deploy.digest(release / 'artifacts' / wheel.name) != deploy.digest(wheel):
        raise deploy.DeploymentError('Installed release differs from CI.')
    timer = 'librus-sync.timer'
    if deploy.service_state(timer).get('ActiveState') != 'active':
        raise deploy.DeploymentError('Routine upgrades require an active sync timer.')
    deadline = time.monotonic() + 2730
    while True:
        deploy.source_sha(deploy.ROOT, sha)
        try:
            deploy.activate(home, sha)
            break
        except deploy.WriterBusy:
            deploy.command(['systemctl', '--user', 'start', timer])
            if time.monotonic() >= deadline:
                raise
            time.sleep(5)
    # The timer may not have exported a snapshot since the link changed.
    for attempt in range(6):
        try:
            deploy.command(['systemctl', '--user', 'start', 'librus-monitor.service'])
            selected = deploy.verify(home)
            break
        except deploy.DeploymentError:
            if attempt == 5:
                raise
            time.sleep(2)
    if selected != release:
        raise deploy.DeploymentError('Unexpected active production release.')


def deliver(targets, sha, folder, dry_run):
    deploy.source_sha(deploy.ROOT, sha)
    item = ci_artifact.find(sha, request=github)
    if not item:
        raise deploy.DeploymentError('No verified CI wheel. Run ci.yml manually on main.')
    wheel = ci_artifact.download(item, folder, request=github)
    for target in targets:
        deploy.source_sha(deploy.ROOT, sha)
        if dry_run:
            print(f'{target} ready for {sha} (artifact {item["id"]}, no activation)')
            continue
        if target == 'dev':
            subprocess.run(['sudo', '-n', '/usr/bin/python3', '-I',
                            deploy.ROOT / 'scripts/release_dev.py', sha, wheel], cwd=deploy.ROOT, check=True)
        else:
            production(sha, wheel)
        print(f'{target} verified {sha}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('targets', choices=['dev', 'prod'], nargs='+')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    if args.targets not in (['dev'], ['prod'], ['dev', 'prod']):
        parser.error('Choose dev, prod or dev prod.')
    os.umask(0o077)
    try:
        # Lock the checkout directory without adding files to the source tree.
        with tempfile.TemporaryDirectory() as folder:
            lock = os.open(deploy.ROOT, os.O_RDONLY)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                sha = deploy.command(['git', '-C', deploy.ROOT, 'rev-parse', 'origin/main'], capture=True)
                deliver(args.targets, sha, folder, args.dry_run)
            finally:
                os.close(lock)
    except deploy.DeploymentError as error:
        parser.exit(1, f'{error}\n')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        parser.exit(1, 'Release failed. Check lock, account, CI artifact and service state.\n')


if __name__ == '__main__':
    main()
