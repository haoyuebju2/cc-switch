"""Recovery and release operations for the trusted custom workflow."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

REPO = "haoyuebju2/cc-switch"
DELAYS = (60, 300, 900)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=240).strip()


def api(path, *args):
    return json.loads(command("gh", "api", f"repos/{REPO}/{path}", *args))


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def recover(version, candidate):
    """Only the original packaging run can authorize reuse, never a retry."""
    name = f"windows-x64-{version}-{candidate}"
    artifacts = api(f"actions/artifacts?name={name}&per_page=100")["artifacts"]
    if not artifacts:
        # Deleted artifacts may disappear from the API entirely. A matching
        # failed delivery may trigger fresh tests, never an untested publish.
        runs = api("actions/workflows/chy.yml/runs?branch=custom&status=failure&per_page=1")
        for run in runs["workflow_runs"]:
            if run["event"] not in ("schedule", "workflow_dispatch"):
                continue
            jobs = api(f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100")["jobs"]
            for job in jobs:
                if job["name"] != "publish" or job["conclusion"] != "failure":
                    continue
                if any(step["name"] == f"Publish {name}" and step["conclusion"] == "failure"
                       for step in job.get("steps", [])):
                    return "expired"
        return "missing"
    for artifact in artifacts:
        ref = artifact.get("workflow_run") or {}
        if artifact["name"] != name or ref.get("head_branch") != "custom":
            continue
        run_id = ref["id"]
        run = api(f"actions/runs/{run_id}")
        if not (run["path"] == ".github/workflows/chy.yml"
                and run["event"] in ("workflow_dispatch", "schedule")
                and run["head_branch"] == "custom"
                and run["head_repository"]["full_name"] == REPO
                and run["head_sha"] == ref["head_sha"]
                and run["conclusion"] == "failure"):
            continue
        jobs = api(f"actions/runs/{run_id}/jobs?filter=latest&per_page=100")["jobs"]
        results = {j["name"]: j["conclusion"] for j in jobs}
        if any(results.get(j) != "success" for j in
               ("prepare", "windows (test)", "windows (package)")):
            return "blocked"
        if results.get("publish") != "failure":
            return "blocked"
        if artifact["expired"]:
            return "expired"
        require(re.fullmatch(r"sha256:[a-f0-9]{64}", artifact.get("digest") or ""),
                "Missing package digest")
        return f"reuse:{int(run_id)}:{int(artifact['id'])}"
    return "missing"


def retry(operation, sleep=time.sleep):
    """Retry transport/process errors only. Integrity failures stop immediately."""
    for delay in (*DELAYS, None):
        try:
            return operation()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if delay is None:
                raise
            print(f"::warning::Release request failed. Retrying in {delay}s.", flush=True)
            sleep(delay)


def release_for(tag):
    # The tag endpoint cannot reliably find an unpublished draft.
    page = 1
    while True:
        releases = api(f"releases?per_page=100&page={page}")
        for release in releases:
            if release["tag_name"] == tag:
                return release
        if len(releases) < 100:
            return None
        page += 1


def check_assets(release, files):
    assets = {a["name"]: a for a in release["assets"]}
    for file in files:
        asset = assets.get(file.name)
        require(asset and asset["state"] == "uploaded" and asset["size"] == file.stat().st_size,
                f"Missing or incomplete release asset: {file.name}")
        if asset.get("digest"):
            require(asset["digest"] == "sha256:" + hashlib.sha256(file.read_bytes()).hexdigest(),
                    f"Asset digest mismatch: {file.name}")


def update_mirror(source):
    # GitHub may reject an upstream CI file change with the limited Actions
    # token. The merge parent and release notes already record the source.
    try:
        command("git", "push", "origin", source + ":refs/heads/upstream")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        print(f"::warning::Could not advance upstream mirror to {source}. "
              "The tested release remains valid.", flush=True)


def publish(version, candidate, notes):
    tag = "chy-v" + version
    msi = f"CC-Switch-CHY-{version}-x64.msi"
    files = [Path("out") / n for n in (msi, msi + ".sig", "latest.json", "SHA256SUMS.txt")]
    require(all(p.is_file() and p.stat().st_size for p in files), "Incomplete signed package")
    custom = os.environ["PROMOTE_CUSTOM"]
    live = command("git", "ls-remote", "origin", "refs/heads/custom", "refs/heads/integration",
                   "refs/tags/" + tag)
    refs = {ref: sha for sha, ref in (line.split() for line in live.splitlines())}
    require(refs.get("refs/heads/custom") in (os.environ["GITHUB_SHA"], custom)
            and refs.get("refs/heads/integration") == candidate, "Candidate superseded")
    require(refs.get("refs/tags/" + tag, candidate) == candidate, "Tag points elsewhere")

    release = release_for(tag)
    if release:
        require(release["target_commitish"] == candidate, "Conflicting release target")
        if not release["draft"]:
            # A PATCH may have succeeded even though the client saw a timeout.
            require(refs.get("refs/tags/" + tag) == candidate, "Published tag missing")
            require(api("releases/latest")["tag_name"] == tag, "Newer release exists")
            # Signatures and publication timestamps can change across runs.
            check_assets(release, files[:1])
            require({p.name for p in files} <= {a["name"] for a in release["assets"]
                                               if a["state"] == "uploaded" and a["size"]},
                    "Incomplete public release")
            return
    else:
        release = api("releases", "-X", "POST", "-f", f"tag_name={tag}",
                      "-f", f"target_commitish={candidate}", "-F", "draft=true",
                      "-f", f"name=CC Switch CHY {version}", "-f", f"body={notes}")
    require(release["draft"] and release["target_commitish"] == candidate, "Unsafe draft")
    command("gh", "release", "upload", tag, *map(str, files), "--clobber", "--repo", REPO)
    path = f"releases/{int(release['id'])}"
    draft = api(path)
    require(draft["draft"] and draft["tag_name"] == tag and
            draft["target_commitish"] == candidate, "Draft changed")
    check_assets(draft, files)
    command("git", "push", "--atomic", "origin", f"{custom}:refs/heads/custom",
            f"{candidate}:refs/heads/release")
    result = api(path, "-X", "PATCH", "-F", "draft=false", "-f", "make_latest=true")
    require(not result["draft"] and result["tag_name"] == tag, "Release still a draft")
    check_assets(result, files)


if __name__ == "__main__":
    mode, version, candidate, *args = sys.argv[1:]
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+", version), "Unexpected version")
    require(re.fullmatch(r"[0-9a-f]{40}", candidate), "Unexpected candidate")
    if mode == "recover":
        print(recover(version, candidate))
    elif mode == "publish":
        retry(lambda: publish(version, candidate, args[0]))
        update_mirror(os.environ["SOURCE_COMMIT"])
    else:
        raise SystemExit("Unknown command")
