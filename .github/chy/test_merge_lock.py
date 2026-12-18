import unittest
import tomllib

from merge_lock import application, resolve


def lock(version, entries):
    deps = "".join(f' "{name}",\n' for name in entries)
    return f'''version = 4

[[package]]
name = "cc-switch"
version = "{version}"
dependencies = [
{deps}]

[[package]]
name = "percent-encoding"
version = "2.3.2"
checksum = "unchanged"
'''


BASE = lock("4.0.55", ["objc2", "png"])
CUSTOM = lock("4.0.55", ["objc2", "percent-encoding", "png"])
UPSTREAM = lock("4.0.57", ["objc2", "plist", "png"])
MANIFEST = '''[package]
name = "cc-switch"
version = "4.0.57"
[dependencies]
percent-encoding = "2.3"
[target.'cfg(target_os = "macos")'.dependencies]
plist = "1"
'''


class MergeLockTests(unittest.TestCase):
    def test_independent_additions_keep_upstream_version_and_platform_dependency(self):
        result, added = resolve(BASE, CUSTOM, UPSTREAM, MANIFEST)
        self.assertEqual(added, ["percent-encoding"])
        self.assertEqual(result, lock("4.0.57", ["objc2", "percent-encoding", "plist", "png"]))

    def test_shared_addition_is_not_duplicated(self):
        same = lock("4.0.57", ["objc2", "percent-encoding", "plist", "png"])
        result, _ = resolve(BASE, CUSTOM, same, MANIFEST)
        self.assertEqual(application(tomllib.loads(result))["dependencies"].count("percent-encoding"), 1)

    def test_refuse_unsafe_deltas(self):
        for custom, upstream, manifest in [
            (CUSTOM.replace("unchanged", "modified"), UPSTREAM, MANIFEST),
            (CUSTOM, UPSTREAM.replace("2.3.2", "3.0.0"), MANIFEST),
            (CUSTOM, UPSTREAM.replace(' "png",', ''), MANIFEST),
            (CUSTOM, UPSTREAM.replace("unchanged", "changed"), MANIFEST),
            (CUSTOM, UPSTREAM + '\n[[package]]\nname = "percent-encoding"\nversion = "1.0.0"\n', MANIFEST),
            (CUSTOM, UPSTREAM, MANIFEST.replace("percent-encoding", "different")),
            (CUSTOM, UPSTREAM, MANIFEST.replace("4.0.57", "4.0.58")),
        ]:
            with self.subTest(custom=custom, upstream=upstream, manifest=manifest):
                with self.assertRaises(ValueError):
                    resolve(BASE, custom, upstream, manifest)


if __name__ == "__main__":
    unittest.main(verbosity=2)
