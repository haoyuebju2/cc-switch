import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import delivery as d

SHA = "1" * 40
VER = "4.0.99.1"
TAG = "chy-v" + VER
FAILED = subprocess.CalledProcessError(1, "gh")


class DeliveryTests(unittest.TestCase):
    def test_rejected_upstream_mirror_does_not_repeat_publication(self):
        with patch.object(d, "command", side_effect=FAILED) as push, patch("builtins.print") as warning:
            d.update_mirror(SHA)
            push.assert_called_once_with("git", "push", "origin", SHA + ":refs/heads/upstream")
            self.assertIn("::warning::", warning.call_args.args[0])

    def test_backoff_and_stop(self):
        waits = []
        with self.assertRaises(subprocess.CalledProcessError):
            d.retry(lambda: (_ for _ in ()).throw(FAILED), waits.append)
        self.assertEqual(waits, [60, 300, 900])
        with self.assertRaises(RuntimeError):
            d.retry(lambda: d.require(False, "unsafe"), waits.append)
        self.assertEqual(waits, [60, 300, 900])

    def test_reuse_gate(self):
        artifact = dict(id=41, name=f"windows-x64-{VER}-{SHA}", expired=False,
                        digest="sha256:" + "0"*64,
                        workflow_run=dict(head_branch="custom", id=17, head_sha=SHA))
        run = dict(path=".github/workflows/chy.yml", head_repository=dict(full_name=d.REPO),
                   event="schedule", head_branch="custom", head_sha=SHA, conclusion="failure")
        jobs = [dict(name=name, conclusion="success")
                for name in ["prepare", "windows (test)", "windows (package)"]]
        jobs.append(dict(name="publish", conclusion="failure"))

        def recover():
            with patch.object(d, "api", side_effect=[dict(artifacts=[artifact]), run, dict(jobs=jobs)]):
                return d.recover(VER, SHA)
        self.assertEqual(recover(), "reuse:17:41")
        artifact["expired"] = True
        self.assertEqual(recover(), "expired")
        jobs[1]["conclusion"] = "failure"
        self.assertEqual(recover(), "blocked")
        run["event"] = "pull_request"
        self.assertEqual(recover(), "missing")
        artifact["name"] = "other"
        self.assertEqual(recover(), "missing")

    def test_deleted_package_requires_matching_failed_release_for_rebuild(self):
        run = dict(id=17, event="schedule")
        step = dict(name=f"Publish windows-x64-{VER}-{SHA}", conclusion="failure")
        job = dict(name="publish", conclusion="failure", steps=[step])

        def recover():
            with patch.object(d, "api", side_effect=[
                    dict(artifacts=[]), dict(workflow_runs=[run]), dict(jobs=[job])]):
                return d.recover(VER, SHA)
        self.assertEqual(recover(), "expired")
        job["conclusion"] = "skipped"
        self.assertEqual(recover(), "missing")
        job["conclusion"] = "failure"
        step["name"] = "Publish another candidate"
        self.assertEqual(recover(), "missing")

    def test_resume_draft_and_lost_response(self):
        # First create returns HTTP 500. The next upload dies midway, then
        # the publish response is lost. Only one release should be created.
        release = dict(id=33, draft=True, tag_name=TAG, target_commitish=SHA)
        attempts, uploads, waits = [], [], []
        published = []

        def api(path, *args):
            if path.startswith("releases?"):
                return published
            if path == "releases/latest":
                return release
            if path == "releases":
                attempts.append("create")
                if len(attempts) == 1:
                    raise FAILED
                published.append(release)
                return release
            self.assertEqual(path, "releases/33")
            if "PATCH" in args:
                release["draft"] = False
                raise FAILED
            return release

        def command(*args):
            if args[:2] == ("git", "ls-remote"):
                refs = ["refs/heads/custom", "refs/heads/integration"]
                if not release["draft"]:
                    refs.append("refs/tags/" + TAG)
                return "\n".join(f"{SHA}\t{ref}" for ref in refs)
            if args[0] == "gh":
                self.assertTrue(release["draft"])
                uploads.append(args)
                if len(uploads) == 1:
                    raise FAILED
                release["assets"] = [
                    dict(name=p.name, state="uploaded", size=1,
                         digest="sha256:" + hashlib.sha256(b"x").hexdigest())
                    for p in Path("out").iterdir()]
            else:
                self.assertEqual(args[:2], ("git", "push"))

        with tempfile.TemporaryDirectory() as tmp, patch.object(d, "api", api), \
                patch.object(d, "command", command), patch.dict(os.environ, {
                    "PROMOTE_CUSTOM": SHA, "GITHUB_SHA": SHA, "SOURCE_COMMIT": SHA}):
            old = Path.cwd()
            try:
                os.chdir(tmp)
                Path("out").mkdir()
                msi = f"CC-Switch-CHY-{VER}-x64.msi"
                for name in [msi, msi + ".sig", "SHA256SUMS.txt", "latest.json"]:
                    (Path("out") / name).write_bytes(b"x")
                d.retry(lambda: d.publish(VER, SHA, "test"), waits.append)
                self.assertEqual(len(published), 1)
                self.assertEqual(len(uploads), 2)
                self.assertEqual(waits, [60, 300, 900])
                release["target_commitish"] = "9" * 40
                with self.assertRaisesRegex(RuntimeError, "Conflicting"):
                    d.publish(VER, SHA, "test")
            finally:
                os.chdir(old)


if __name__ == "__main__":
    with patch("builtins.print"):
        unittest.main(verbosity=2)
