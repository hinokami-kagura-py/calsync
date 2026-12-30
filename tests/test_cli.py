"""初回の実行で、まだ無い作業フォルダを作れるか。"""
import tempfile
import unittest
from pathlib import Path

from calsync.cli import Lock


class LockTest(unittest.TestCase):
    def test_creates_workdir(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d) / "test_run"
            with Lock(w):
                self.assertTrue((w / "calsync.lock").exists())
            self.assertFalse((w / "calsync.lock").exists())


if __name__ == "__main__":
    unittest.main()
