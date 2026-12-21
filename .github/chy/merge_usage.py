"""Replay only a nullable trailing request-log projection on the CHY scopes."""
from pathlib import Path
import re
import subprocess
import tempfile

STATS = "src-tauri/src/services/usage_stats.rs"
SOURCE = "proxy_request_logs"
SCOPED = "{detail_table}"
DEVICE = "{device_column}"
JOIN = "\n             FROM "
START = "{logs_fresh_input} AS fresh_input_tokens"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def replace_once(text, old, new):
    require(text.count(old) == 1, f"ambiguous or missing fragment: {old}")
    return text.replace(old, new)


def tail(text, start, table):
    require(text.count(start) == 1, f"unexpected projection: {start}")
    columns, sep, rest = text.split(start)[1].partition(JOIN)
    require(sep and rest.startswith(table + " l\n"), "unexpected source")
    return columns


def fields(sql):
    require(re.fullmatch(r"(?:,\s+l\.[a-z][a-z0-9_]*)*", sql), "expected plain columns")
    return re.findall(r"l\.([a-z][a-z0-9_]*)", sql)


def resolve(base, custom, upstream):
    old = tail(base, START, SOURCE)
    new = tail(upstream, START, SOURCE)
    require(tail(custom, START, SCOPED) == old + DEVICE, "custom projection changed")
    before, after = fields(old), fields(new)
    require(after[:len(before)] == before and len(after) > len(before)
            and len(set(after)) == len(after), "not an append-only projection")
    additions = after[len(before):]
    require(tail(upstream, "{detail_fresh_input} AS fresh_input_tokens", SOURCE) == new,
            "detail and list projections differ")
    for i, name in enumerate(after, 27):
        require(f"pub {name}: Option<String>," in upstream
                and f"{name}: row.get({i})?," in upstream, "unknown field type or order")
    require(custom.count('log.device_id = row.get("remote_device_id")?;') == 2,
            "device id must be read by name")

    # Undo only the fork's list suffix. Git must merge everything else cleanly.
    plain = replace_once(custom, START + old + DEVICE + JOIN + SCOPED,
                         START + old + JOIN + SOURCE)
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder) / name for name in ("custom", "base", "upstream")]
        for path, text in zip(paths, [plain, base, upstream]):
            path.write_bytes(text.encode())
        merged = subprocess.check_output(["git", "merge-file", "-p", *paths]).decode()
    merged = replace_once(merged, START + new + JOIN + SOURCE,
                          START + new + DEVICE + JOIN + SCOPED)
    merged = replace_once(merged, "{fresh_input}" + old + ", l.remote_device_id",
                          "{fresh_input}" + new + ", l.remote_device_id")

    # v1 remote records do not transmit these optional local fields.
    for key, extra in [("DETAIL_UNION_COLUMNS", additions),
                       ("REMOTE_DETAIL_COLUMNS", ["NULL AS " + n for n in additions])]:
        prefix = f'const {key}: &str = "'
        require(merged.count(prefix) == 1, "missing scope projection")
        body = merged.split(prefix)[1].split('"')[0]
        require(all(not re.search(rf"\b{name}\b", body) for name in additions),
                "scope column already exists")
        merged = replace_once(merged, prefix + body + '";',
                              prefix + body + ", \\\n    " + ", ".join(extra) + '";')
    return merged, additions


def git(*args):
    return subprocess.check_output(["git", *args]).decode()


if __name__ == "__main__":
    files = set(git("diff", "--name-only", "--diff-filter=U").splitlines())
    require(STATS in files and files <= {STATS, "src-tauri/Cargo.lock"}, "unexpected conflicts")
    stages = git("ls-files", "-u", "--", STATS).splitlines()
    require(len(stages) == 3 and all(s.startswith("100644 ") for s in stages),
            "expected three regular files")
    result, added = resolve(*(git("show", f":{stage}:{STATS}") for stage in (1, 2, 3)))
    Path(STATS).write_bytes(result.encode())
    subprocess.run(["git", "add", "--", STATS], check=True)
    print("Merged optional usage fields across device scopes:", ", ".join(added))
