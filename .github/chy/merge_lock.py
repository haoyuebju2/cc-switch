"""Resolve additive cc-switch dependency conflicts without running Cargo in prepare."""
from pathlib import Path
import re
import subprocess
import tomllib

LOCK = "src-tauri/Cargo.lock"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def application(lock):
    packages = [p for p in lock["package"] if p["name"] == "cc-switch" and "source" not in p]
    require(len(packages) == 1, "expected one workspace package named cc-switch")
    return packages[0]


def resolve(base_text, custom_text, upstream_text, manifest):
    base, custom, upstream = [tomllib.loads(text) for text in (base_text, custom_text, upstream_text)]
    base_deps, custom_deps, upstream_deps = [
        set(application(doc)["dependencies"]) for doc in (base, custom, upstream)]
    require(base_deps <= custom_deps and base_deps <= upstream_deps,
            "dependency removal or version change needs review")
    # Only replay the fork's direct additions. Never discard a custom package,
    # checksum, source, version or other change in favour of the upstream lock.
    application(custom)["dependencies"] = application(base)["dependencies"]
    require(custom == base, "custom lock changed outside the direct dependency list")
    additions = custom_deps - base_deps
    require(additions, "no additive CHY dependencies")
    cargo = tomllib.loads(manifest)
    app = application(upstream)
    require(cargo["package"]["name"] == "cc-switch" and cargo["package"]["version"] == app["version"],
            "manifest does not match upstream application version")
    for name in additions:
        require(re.fullmatch(r"[a-zA-Z0-9_-]+", name) and name in cargo.get("dependencies", {}),
                "custom dependency missing from Cargo.toml or version-qualified")
        before, after = [[p for p in doc["package"] if p["name"] == name] for doc in (base, upstream)]
        require(len(before) == 1 and before == after, f"changed or ambiguous locked package: {name}")
        require(not any(dep.startswith(name + " ") for dep in upstream_deps),
                f"ambiguous workspace dependency: {name}")

    # Preserve the exact upstream file except for new direct entries.
    match = re.search(r'(?m)^\[\[package\]\]\nname = "cc-switch"\nversion = "[^"\n]+"\n'
                      r'dependencies = \[\n(?P<deps>(?: "[^"\n]+",\n)+)\]', upstream_text)
    require(match, "unrecognized Cargo.lock layout")
    require(app["dependencies"] == sorted(upstream_deps), "unexpected dependency order")
    merged = sorted(upstream_deps | additions)
    result = (upstream_text[:match.start("deps")] +
              "".join(f' "{dep}",\n' for dep in merged) + upstream_text[match.end("deps"):])
    app["dependencies"] = merged
    require(tomllib.loads(result) == upstream, "unexpected lockfile changes")
    return result, sorted(additions)


def git(*args):
    return subprocess.check_output(["git", *args]).decode("utf-8")


def main():
    require(git("diff", "--name-only", "--diff-filter=U").splitlines() == [LOCK],
            "expected only a Cargo.lock conflict")
    require(all(line.startswith("100644 ") for line in git("ls-files", "-u", "--", LOCK).splitlines()),
            "expected regular files")
    result, additions = resolve(*(git("show", f":{stage}:{LOCK}") for stage in (1, 2, 3)),
                                git("show", ":src-tauri/Cargo.toml"))
    Path(LOCK).write_bytes(result.encode("utf-8"))
    subprocess.run(["git", "add", "--", LOCK], check=True)
    print("Merged Cargo.lock direct dependencies:", ", ".join(additions))


if __name__ == "__main__":
    main()
