import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from dam.errors import DamError, UsageError
from dam.model import new_yard
from dam.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / ".dam")

    def test_reads_do_not_create_configuration(self):
        self.assertEqual(self.store.list_objects("yard"), [])
        with self.assertRaises(DamError):
            self.store.load_object("yard", "dev")
        self.assertFalse(self.store.root.exists())

    def test_atomic_update_keeps_previous_state_on_replace_failure(self):
        state = new_yard("dev", "coding", "alice", 501, "staff", 20)
        with self.store.registry_lock():
            self.store.save_object("yard", state, create=True)
        changed = new_yard("dev", "other", "alice", 501, "staff", 20)
        with (
            mock.patch.object(Path, "replace", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
            self.store.registry_lock(),
        ):
            self.store.save_object("yard", changed)
        self.assertEqual(self.store.load_object("yard", "dev"), state)
        self.assertEqual(
            [path.name for path in self.store.object_dir("yard", "dev").iterdir()],
            ["yard.json"],
        )

    def test_lock_creates_private_root_and_preserves_existing_permissions(self):
        root = self.store.root
        with self.store.registry_lock():
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)

        root.chmod(0o755)
        with self.store.registry_lock():
            self.assertEqual(root.stat().st_mode & 0o777, 0o755)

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

    def test_registration_is_private_and_cannot_be_overwritten(self):
        state = new_yard("dev", "coding", "alice", 501, "staff", 20)
        with self.assertRaises(DamError):
            self.store.save_object("yard", state)
        self.assertFalse(self.store.root.exists())
        self.store.save_object("yard", state, create=True)
        path = self.store.object_path("yard", "dev")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(DamError):
            self.store.save_object("yard", dict(state, blueprint="other"), create=True)
        self.assertEqual(self.store.load_object("yard", "dev"), state)
        path.write_text("not json")
        with self.assertRaises(DamError):
            self.store.load_object("yard", "dev")
        self.assertEqual(path.read_text(), "not json")

    def test_read_and_unlink_yard_directory(self):
        state = new_yard("dev", "coding", "alice", 501, "staff", 20)
        directory = self.store.object_dir("yard", "dev")
        target = self.store.root / "external"
        with self.store.registry_lock():
            self.store.save_object("yard", state, create=True)
            directory.rename(target)
            directory.symlink_to(target)
            self.assertEqual(self.store.list_objects("yard"), ["dev"])
            self.assertEqual(self.store.load_object("yard", "dev"), state)
            self.store.delete_object("yard", "dev")
        self.assertFalse(directory.is_symlink())
        self.assertTrue((target / "yard.json").is_file())

    def test_read_and_unlink_yard_file_with_other_files_present(self):
        state = new_yard("dev", "coding", "alice", 501, "staff", 20)
        path = self.store.object_path("yard", "dev")
        target = self.store.root / "external.json"
        sibling = path.parent / "notes"
        with self.store.registry_lock():
            self.store.save_object("yard", state, create=True)
            path.rename(target)
            path.symlink_to(target)
            sibling.write_text("keep")
            self.assertEqual(self.store.list_objects("yard"), ["dev"])
            self.assertEqual(self.store.load_object("yard", "dev"), state)
            self.store.delete_object("yard", "dev")
        self.assertFalse(path.is_symlink())
        self.assertTrue(target.is_file())
        self.assertEqual(sibling.read_text(), "keep")

    def test_delete_does_not_follow_linked_yards_directory(self):
        state = new_yard("dev", "coding", "alice", 501, "staff", 20)
        yards = self.store.root / "yards"
        target = self.store.root / "external"
        with self.store.registry_lock():
            self.store.save_object("yard", state, create=True)
            yards.rename(target)
            yards.symlink_to(target)
            with self.assertRaises(DamError):
                self.store.delete_object("yard", "dev")
        self.assertEqual(self.store.load_object("yard", "dev"), state)

    def test_create_does_not_replace_dangling_registration(self):
        state = new_yard("dev", "coding", "alice", 501, "staff", 20)
        path = self.store.object_path("yard", "dev")
        path.parent.mkdir(parents=True)
        path.symlink_to("offline")
        with self.store.registry_lock():
            with self.assertRaises(DamError):
                self.store.save_object("yard", state, create=True)
            self.assertEqual(path.readlink(), Path("offline"))
            self.store.delete_object("yard", "dev")
        self.assertFalse(path.is_symlink())

    def test_invalid_identity_and_hostname_are_rejected(self):
        valid = new_yard("dev", "coding", "alice", 501, "staff", 20)
        for key, value in (
            ("username", "root"),
            ("uid", 0),
            ("gid", True),
            ("group", "-bad"),
            ("name", "bad.name"),
            ("blueprint", "Coding"),
            ("blueprint", "coDing"),
        ):
            with self.subTest(key=key, value=value):
                state = valid.copy()
                state[key] = value
                with self.assertRaises(UsageError):
                    self.store.save_object("yard", state, create=True)
