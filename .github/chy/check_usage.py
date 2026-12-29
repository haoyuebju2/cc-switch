"""Fail the CHY release if a required usage test is missing, skipped or fails."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

RCLONE = "rclone-v1.76.1-windows-amd64"
SHA256 = "dd427474e0cdb8bf1461c742340c893f153ec7bede92e5c1c80659248ec1dfa8"


def require(passed, required):
    missing = set(required) - set(passed)
    if missing:
        raise SystemExit("Required tests not passed: " + ", ".join(sorted(missing)))
    print("Verified:", ", ".join(required), flush=True)


def check_ui(report):
    suites = json.loads(Path(report).read_text(encoding="utf-8"))["testResults"]
    passed = {case["title"] for suite in suites for case in suite["assertionResults"]
              if case["status"] == "passed"}
    require(passed, [
        "downloads only once per visit and keeps manual sync available",
        "does not pull when a publisher opens Usage",
        "preserves the upload interval in on-demand download mode and shows local traffic",
        "defaults to this device and switches every query to all devices",
        "keeps the selected device when exporting filtered usage",
        "filters to a single remote device",
        "displays CHY revisions and preserves other versions",
    ])


def run_tests(filters, required, extra=()):
    args = ["cargo", "test", "--locked", "--manifest-path", "src-tauri/Cargo.toml",
            "--lib", "--", *filters, *extra, "--test-threads=2"]
    proc = subprocess.run(args, stdout=subprocess.PIPE, encoding="utf-8", errors="replace")
    print(proc.stdout, flush=True)
    proc.check_returncode()
    passed = {line.split(" ... ")[0].split("::")[-1] for line in proc.stdout.splitlines()
              if line.startswith("test ") and line.endswith(" ... ok")}
    require(passed, required)


def start(procs, exe, kind, root, auth):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    addr = f"127.0.0.1:{port}"
    proc = subprocess.Popen([str(exe), "serve", kind, str(root), "--addr", addr,
                             "--config", "NUL", *auth], creationflags=subprocess.CREATE_NO_WINDOW,
                            stderr=subprocess.DEVNULL)
    procs.append(proc)
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError(f"Local {kind} test server exited with {proc.returncode}")
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return "http://" + addr
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Local test service did not start")


def check_live(root):
    archive = root / (RCLONE + ".zip")
    if not os.environ.get("GITHUB_ACTIONS") and os.environ.get("CHY_TEST_ARCHIVE"):
        archive = Path(os.environ["CHY_TEST_ARCHIVE"])
    else:
        urls = ["https://github.com/rclone/rclone/releases/download/v1.76.1/",
                "https://downloads.rclone.org/v1.76.1/",
                "https://github.com/rclone/rclone/releases/download/v1.76.1/"]
        for attempt, base in enumerate(urls):
            try:
                url = urllib.request.Request(base + archive.name, headers={"User-Agent": "CC-Switch-CHY-CI"})
                with urllib.request.urlopen(url, timeout=90) as response:
                    archive.write_bytes(response.read())
                break
            except OSError:
                if attempt == len(urls) - 1:
                    raise
                time.sleep(3)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise RuntimeError("Unexpected rclone archive digest")
    with zipfile.ZipFile(archive) as z:
        exe = z.extract(RCLONE + "/rclone.exe", root)
    procs = []
    try:
        (root / "dav").mkdir()
        (root / "s3" / "usage-it").mkdir(parents=True)
        pw, sk = secrets.token_hex(16), secrets.token_hex(24)
        dav = start(procs, exe, "webdav", root / "dav", ["--user", "alice", "--pass", pw])
        s3 = start(procs, exe, "s3", root / "s3", ["--auth-key", "AKIDTEST," + sk])
        os.environ.update(NO_PROXY="127.0.0.1,localhost", USAGE_SYNC_IT_WEBDAV_URL=dav + "/",
                          USAGE_SYNC_IT_WEBDAV_USER="alice", USAGE_SYNC_IT_WEBDAV_PASS=pw,
                          USAGE_SYNC_IT_S3_ENDPOINT=s3, USAGE_SYNC_IT_S3_BUCKET="usage-it",
                          USAGE_SYNC_IT_S3_AK="AKIDTEST", USAGE_SYNC_IT_S3_SK=sk)
        run_tests(["usage_sync::tests_http::live"], [
            "live_webdav_five_device_dashboard", "live_webdav_multi_device_end_to_end",
            "live_s3_multi_device_end_to_end",
        ], ["--ignored"])
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


def check_backend():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "app").mkdir()
        os.environ["CC_SWITCH_TEST_HOME"] = str(root / "app")
        run_tests(["usage_sync", "usage_stats", "usage_export", "usage_rollup", "database::tests",
                   "create_tables_adds_reasoning_columns_to_released_databases",
                   "database::backup", "services::s3"], [
            "independent_deadlines_legacy_and_page_mode", "one_way_sync_counts_only_transferred_objects",
            "traffic_accumulates_and_resets_at_local_month_boundary", "two_devices_aggregate_and_filter",
            "deduplicated_history_keeps_exact_tokens_costs_and_dimensions",
            "rollup_transition_keeps_full_day_totals",
            "fractional_rollup_latency_exports_without_changing_source",
            "filtered_exports_follow_device_scope_and_deduplicate",
            "scoped_request_metadata_stays_separate_from_device_id",
            "create_tables_adds_reasoning_columns_to_released_databases",
        ])
        check_live(root)


if __name__ == "__main__":
    if sys.argv[1:] == ["backend"]:
        check_backend()
    elif len(sys.argv) == 3 and sys.argv[1] == "ui":
        check_ui(sys.argv[2])
    else:
        raise SystemExit("Expected backend or ui <report>")
