import fcntl
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest import mock

from dam.errors import DamError, UsageError
from dam.model import new_workspace
from dam.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "dam")

    def test_read_only_commands_do_not_create_directories(self):
        self.assertEqual(self.store.list_names(), [])
        with self.assertRaises(DamError):
            self.store.load("dev")
        self.assertFalse(self.store.root.exists())

    def test_create_then_atomic_save_preserves_tombstones(self):
        state = new_workspace("dev")
        state["users"]["alice"] = {
            "uid": 2000,
            "gid": 2000,
            "active": False,
            "profile": "gone.sh",
        }
        self.store.create(state)
        with self.assertRaises(DamError):
            self.store.create(state)
        self.assertEqual(self.store.load("dev"), state)
        self.assertEqual(self.store.list_names(), ["dev"])
        self.assertEqual(self.store.root.stat().st_mode & 0o777, 0o700)

    def test_save_requires_registered_workspace(self):
        with self.assertRaisesRegex(DamError, "^Workspace is not registered: dev$"):
            self.store.save(new_workspace("dev"))
        self.assertFalse(self.store.workspace_dir("dev").exists())
        self.assertEqual(self.store.list_names(), [])

    def test_save_updates_workspace_created_by_another_store(self):
        state = new_workspace("dev")
        self.store.create(state)
        changed = deepcopy(state)
        changed["users"]["node"]["profile"] = "other.sh"

        Store(self.store.root).save(changed)

        self.assertEqual(self.store.load("dev"), changed)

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

    def test_concurrent_create_does_not_overwrite_registered_state(self):
        first = new_workspace("dev")
        second = deepcopy(first)
        second["users"]["node"]["profile"] = "other.sh"
        other_store = Store(self.store.root)
        first_saving = threading.Event()
        finish_first = threading.Event()
        second_waiting_or_finished = threading.Event()
        save = self.store._save_locked
        flock = fcntl.flock
        lock_owner = None

        def pause_first_save(state):
            first_saving.set()
            if not finish_first.wait(timeout=5):
                raise TimeoutError("First registration was not released")
            save(state)

        def observe_lock_contention(fd, operation):
            nonlocal lock_owner
            if operation != fcntl.LOCK_EX:
                if operation == fcntl.LOCK_UN:
                    lock_owner = None
                return flock(fd, operation)
            if lock_owner == threading.get_ident():
                raise AssertionError("Workspace lock was acquired twice")
            try:
                flock(fd, operation | fcntl.LOCK_NB)
            except BlockingIOError:
                second_waiting_or_finished.set()
                flock(fd, operation)
            lock_owner = threading.get_ident()

        def create_second():
            try:
                other_store.create(second)
            finally:
                second_waiting_or_finished.set()

        with (
            mock.patch.object(self.store, "_save_locked", side_effect=pause_first_save),
            mock.patch("dam.store.fcntl.flock", side_effect=observe_lock_contention),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            first_result = executor.submit(self.store.create, first)
            try:
                self.assertTrue(first_saving.wait(timeout=5))
                second_result = executor.submit(create_second)
                self.assertTrue(second_waiting_or_finished.wait(timeout=5))
            finally:
                finish_first.set()
            first_result.result(timeout=5)
            with self.assertRaisesRegex(
                DamError, "^Workspace is already registered: dev$"
            ):
                second_result.result(timeout=5)
        self.assertEqual(self.store.load("dev"), first)

    def test_save_waits_for_create_to_finish_registration(self):
        first = new_workspace("dev")
        changed = deepcopy(first)
        changed["users"]["node"]["profile"] = "other.sh"
        other_store = Store(self.store.root)
        first_saving = threading.Event()
        finish_first = threading.Event()
        second_waiting_or_finished = threading.Event()
        second_waiting = threading.Event()
        save = self.store._save_locked
        flock = fcntl.flock
        lock_owner = None

        def pause_first_save(state):
            first_saving.set()
            if not finish_first.wait(timeout=5):
                raise TimeoutError("First registration was not released")
            save(state)

        def observe_lock_contention(fd, operation):
            nonlocal lock_owner
            if operation != fcntl.LOCK_EX:
                if operation == fcntl.LOCK_UN:
                    lock_owner = None
                return flock(fd, operation)
            if lock_owner == threading.get_ident():
                raise AssertionError("Workspace lock was acquired twice")
            try:
                flock(fd, operation | fcntl.LOCK_NB)
            except BlockingIOError:
                second_waiting.set()
                second_waiting_or_finished.set()
                flock(fd, operation)
            lock_owner = threading.get_ident()

        def save_second():
            try:
                other_store.save(changed)
            finally:
                second_waiting_or_finished.set()

        with (
            mock.patch.object(self.store, "_save_locked", side_effect=pause_first_save),
            mock.patch("dam.store.fcntl.flock", side_effect=observe_lock_contention),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            first_result = executor.submit(self.store.create, first)
            try:
                self.assertTrue(first_saving.wait(timeout=5))
                second_result = executor.submit(save_second)
                self.assertTrue(second_waiting_or_finished.wait(timeout=5))
                self.assertTrue(second_waiting.is_set())
                self.assertFalse(second_result.done())
                self.assertFalse(
                    (self.store.workspace_dir("dev") / "workspace.json").exists()
                )
            finally:
                finish_first.set()
            first_result.result(timeout=5)
            second_result.result(timeout=5)
        self.assertEqual(self.store.load("dev"), changed)

    def test_failed_replace_keeps_old_state_and_cleans_temporary(self):
        state = new_workspace("dev")
        self.store.create(state)
        changed = deepcopy(state)
        changed["users"]["node"]["profile"] = "dev.sh"
        with (
            mock.patch.object(Path, "replace", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            self.store.save(changed)
        self.assertEqual(self.store.load("dev"), state)
        self.assertEqual(
            [p.name for p in self.store.workspace_dir("dev").iterdir()],
            ["workspace.json"],
        )

    def test_corrupt_registry_is_not_silently_replaced(self):
        self.store.create(new_workspace("dev"))
        path = self.store.workspace_dir("dev") / "workspace.json"
        path.write_text("not json")
        with self.assertRaises(DamError):
            self.store.load("dev")
        self.assertEqual(path.read_text(), "not json")

    def test_duplicate_ids_include_inactive_accounts(self):
        state = new_workspace("dev")
        state["users"]["alice"] = {
            "uid": 1000,
            "gid": 2000,
            "active": False,
            "profile": None,
        }
        with self.assertRaises(UsageError):
            self.store.create(state)

    def test_invalid_workspace_names_rejected(self):
        for name in ("../dev", "", "한글", "has space", ".hidden"):
            with self.subTest(name=name), self.assertRaises(UsageError):
                new_workspace(name)
