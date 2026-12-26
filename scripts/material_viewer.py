#!/usr/bin/env python3
"""Capture the local viewer in Chrome with a test-only loopback fixture."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import threading


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for fictional browser evidence")
    parser.add_argument("--checkout", type=Path, default=ROOT)
    parser.add_argument("--node-modules", required=True, type=Path, help="Directory containing playwright and axe-core")
    parser.add_argument("--chrome", required=True, type=Path, help="Google Chrome executable")
    audit = parser.add_mutually_exclusive_group()
    audit.add_argument("--baseline", type=Path, help="Also compare with report.json from the unchanged checkout")
    audit.add_argument("--report-only", action="store_true", help="Capture the old UI, including existing accessibility failures")
    parser.add_argument("--pilot", action="store_true", help="Check the Archive journey only")
    args = parser.parse_args()
    checkout = args.checkout.resolve()
    sys.path[:0] = [str(checkout), str(ROOT / "tests")]
    from http.server import ThreadingHTTPServer

    from local_eval.web import Handler
    from test_material_viewer import viewer_fixture

    args.output.mkdir(mode=0o700, parents=True)
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout,
                              capture_output=True, text=True, check=False).stdout.strip()
    with viewer_fixture() as ids, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        settings = dict(base=f"http://127.0.0.1:{server.server_port}", ids=ids,
                        output=str(args.output.resolve()), modules=str(args.node_modules.resolve()),
                        chrome=str(args.chrome.resolve()), pilot=args.pilot,
                        baseline=str(args.baseline.resolve()) if args.baseline else "",
                        reportOnly=args.report_only,
                        revision=revision or "exported checkout")
        try:
            subprocess.run(["node", str(ROOT / "scripts/material_viewer.cjs")],
                           input=json.dumps(settings), text=True, check=True)
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    main()
