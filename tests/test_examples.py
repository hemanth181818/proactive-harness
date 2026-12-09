"""Every "after" example in examples/d2c-brand/style/before-after.md passes the composer's checks."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
from proactive_harness import compose as C  # noqa: E402

TAGS = {"<@Asha>": "<@111111111111111111>", "<@Bala>": "<@222222222222222222>", "<@Tara>": "<@333333333333333333>"}


class Examples(unittest.TestCase):
    def test_after_examples_pass(self):
        text = open(os.path.join(ROOT, "examples", "d2c-brand", "style", "before-after.md"), encoding="utf-8").read()
        blocks = re.findall(r"```\n(.*?)\n```", text, re.S)
        self.assertEqual(len(blocks), 10)
        for b in blocks:
            for k, v in TAGS.items():
                b = b.replace(k, v)
            self.assertIsNone(re.search(r"\b[KSFD]\d{2,6}\b", b), b)  # refs are internal: never shown
            if "small things:" in b or b.startswith("7 days after"):  # a digest: numbered lines, no footer
                self.assertLessEqual(len(b.split("\n")), 7)
                continue
            C.check(b)


if __name__ == "__main__":
    unittest.main()
