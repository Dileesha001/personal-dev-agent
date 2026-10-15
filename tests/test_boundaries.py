import os
from pathlib import Path
import unittest
from unittest.mock import patch

from personal_dev_agent.agent.loop import reply
from personal_dev_agent.policy.access import allows


class Boundaries(unittest.TestCase):
    def test_offline_default_and_blocked_paid_provider(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIn("offline mock", reply("hello"))
        with patch.dict(os.environ, {"MODEL_PROVIDER": "openai"}):
            with self.assertRaises(ValueError):
                reply("must not send")

    def test_workspace_boundary_and_denied_writes(self):
        root = Path.cwd()
        self.assertTrue(allows("read_workspace", root / "README.md", root))
        self.assertFalse(allows("read_workspace", root / ".." / "outside.txt", root))
        self.assertFalse(allows("write_workspace", root / "README.md", root))
        self.assertFalse(allows("deploy", root, root))


if __name__ == "__main__":
    unittest.main()
