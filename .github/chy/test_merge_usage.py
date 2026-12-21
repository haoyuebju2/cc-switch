"""Fixture uses the same column suffixes as the v4.0.58 and .59 conflicts."""
import subprocess
import unittest

from merge_usage import DEVICE, JOIN, SCOPED, SOURCE, START, resolve


def fixture(names, scoped=False):
    suffix = "".join(", l." + n for n in names)
    sql = START + suffix + (DEVICE if scoped else "") + JOIN + (SCOPED if scoped else SOURCE)
    detail = "{detail_fresh_input} AS fresh_input_tokens" + suffix + JOIN + SOURCE
    text = f"{sql} l\nJOIN\nWHERE\nORDER\nLIMIT\n\n{detail} l\n"
    text += "detail\nend\n\n\n"
    for i, name in enumerate(names, 27):
        text += f"pub {name}: Option<String>,\n{name}: row.get({i})?,\n"
    text += "\nend\n\nbottom\n\n"
    if scoped:
        text += ('log.device_id = row.get("remote_device_id")?;\n' * 2
                 + "{fresh_input}" + suffix + ", l.remote_device_id\n"
                 + 'const DETAIL_UNION_COLUMNS: &str = "request_id";\n'
                 + 'const REMOTE_DETAIL_COLUMNS: &str = "rl.request_id";\n')
    return text


class UsageMerge(unittest.TestCase):
    def test_append(self):
        for old in [[], ["earlier"]]:
            fields = old + ["reasoning_effort", "pricing_tier"]
            text, added = resolve(fixture(old), fixture(old, True), fixture(fields))
            self.assertEqual(added, fields[len(old):])
            self.assertIn("l.pricing_tier{device_column}" + JOIN + SCOPED, text)
            self.assertIn("l.pricing_tier, l.remote_device_id", text)
            self.assertIn("NULL AS reasoning_effort, NULL AS pricing_tier", text)

    def test_reject(self):
        old = ["existing"]
        incoming = fixture(old + ["extra"])
        for changed in [fixture([]), fixture(["extra", "existing"]), fixture(old * 2),
                        incoming.replace("Option<String>", "String"),
                        incoming.replace("row.get(28)", "row.get(29)"),
                        incoming.replace("l.extra", "other.extra", 1),
                        incoming.replace("l.extra", "l.wrong", 1),
                        incoming.replace("JOIN", "JOIN changed").replace("WHERE", "changed")]:
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                resolve(fixture(old), fixture(old, True).replace("WHERE", "custom"), changed)


if __name__ == "__main__":
    unittest.main()
