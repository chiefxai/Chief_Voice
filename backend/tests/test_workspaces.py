import tempfile
import unittest
from pathlib import Path

from voice_platform.workspaces import WorkspaceStore


class WorkspaceStoreTests(unittest.TestCase):
    def test_created_workspace_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calls.sqlite3")
            workspace = WorkspaceStore(path).create("Support")
            self.assertEqual(WorkspaceStore(path).list(), [workspace])
            self.assertEqual(workspace["label"], "Support")
