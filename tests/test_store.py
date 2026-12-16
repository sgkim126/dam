import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dam.errors import UsageError
from dam.model import new_workspace
from dam.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / ".dam")

    def test_lock_serializes_updates(self):
        first = threading.Event()
        release = threading.Event()
        second = threading.Event()

        def hold():
            with self.store.registry_lock():
                first.set()
                self.assertTrue(release.wait(3))

        def wait():
            self.assertTrue(first.wait(3))
            with Store(self.store.root).registry_lock():
                second.set()

        with ThreadPoolExecutor(max_workers=2) as workers:
            a = workers.submit(hold)
            b = workers.submit(wait)
            self.assertTrue(first.wait(3))
            self.assertFalse(second.wait(0.1))
            release.set()
            a.result(timeout=3)
            b.result(timeout=3)
        self.assertTrue(second.is_set())

    def test_invalid_workspace_names_rejected(self):
        for name in ("../dev", "", "한글", "has space", ".hidden"):
            with self.subTest(name=name), self.assertRaises(UsageError):
                new_workspace(name)
