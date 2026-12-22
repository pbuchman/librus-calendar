"""Find a tested wheel in this repository's CI, never by branch name alone."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile

REPO = 'pbuchman/librus-calendar'


def api(path):
    return subprocess.check_output(['gh', 'api', f'repos/{REPO}/actions/{path}'])


def find(sha, *, pr_only=False, request=api):
    runs = json.loads(request(f'workflows/ci.yml/runs?head_sha={sha}&status=success&per_page=100'))
    candidates = runs['workflow_runs']
    if not pr_only and not any(
            run['head_sha'] == sha and run['conclusion'] == 'success'
            and run['event'] in ('push', 'workflow_dispatch') and run['head_branch'] == 'main'
            and (run.get('head_repository') or {}).get('full_name') == REPO for run in candidates):
        return None
    for run in candidates:
        if (run['head_sha'] != sha or run['conclusion'] != 'success'
                or (run.get('head_repository') or {}).get('full_name') != REPO
                or not (run['event'] == 'pull_request' or
                        (not pr_only and run['event'] in ('push', 'workflow_dispatch')
                         and run['head_branch'] == 'main'))):
            continue
        artifacts = json.loads(request(f"runs/{run['id']}/artifacts"))
        for item in artifacts['artifacts']:
            if (item['name'] == f"wheel-{sha}-{run['run_attempt']}" and not item['expired']
                    and re.fullmatch('sha256:[0-9a-f]{64}', item.get('digest') or '')):
                return item
    return None


def download(item, folder, *, request=api):
    data = request(f"artifacts/{item['id']}/zip")
    if 'sha256:' + hashlib.sha256(data).hexdigest() != item['digest']:
        raise ValueError('CI artifact digest mismatch')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        name, = archive.namelist()
        if not re.fullmatch(r'librus_calendar-[\w.]+-py3-none-any\.whl', name):
            raise ValueError('Unexpected CI wheel')
        wheel = Path(folder) / name
        wheel.write_bytes(archive.read(name))
        return wheel


if __name__ == '__main__':
    try:
        item = find(sys.argv[1], pr_only=True)
    except (subprocess.CalledProcessError, KeyError, ValueError):
        print('Cannot confirm PR artifact, running full validation.', file=sys.stderr)
        item = None
    print('reuse=' + ('true' if item else 'false'))
