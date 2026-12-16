import errno
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from dam.cli import parser
from dam.errors import UsageError
from dam.store import Store


class BlueprintTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.store.blueprint_dir("coding")
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def blueprint(self, *argv):
        args = parser().parse_args(["blueprint", *argv])
        args.handler(args, self.store)

    def test_create_scaffolds_without_overwriting(self):
        self.blueprint("create", "coding")
        self.assertTrue((self.path / "home").is_dir())
        for script in ("local.sh", "sudo.sh"):
            self.assertEqual((self.path / script).read_bytes(), b"")
        (self.path / "local.sh").write_text("echo first")
        with self.assertRaises(FileExistsError):
            self.blueprint("create", "coding")
        self.assertEqual((self.path / "local.sh").read_text(), "echo first")

    def test_create_cleans_up_failed_initialization_and_allows_retry(self):
        touch = Path.touch
        failure = OSError(errno.ENOSPC, "No space left on device")

        def fail_local(script, *args, **kwargs):
            if script.name == "local.sh":
                self.assertTrue((self.path / "sudo.sh").is_file())
                raise failure
            return touch(script, *args, **kwargs)

        with (
            mock.patch.object(Path, "touch", fail_local),
            self.assertRaises(OSError) as error,
        ):
            self.blueprint("create", "coding")
        self.assertIs(error.exception, failure)
        self.assertFalse(self.path.exists())

        self.blueprint("create", "coding")
        self.assertEqual(self.output.getvalue(), f"{self.path}\n")
        self.assertTrue((self.path / "home").is_dir())
        for script in ("sudo.sh", "local.sh"):
            self.assertEqual((self.path / script).read_bytes(), b"")

    def test_create_accepts_only_portable_names(self):
        for name in ("python3.12", "node_20", "my-tools"):
            with self.subTest(name=name):
                self.blueprint("create", name)
                self.assertTrue(self.store.blueprint_dir(name).is_dir())
        for name in ("Coding", "coDing", "..", ".hidden", "../escape"):
            with self.subTest(name=name), self.assertRaises(UsageError):
                self.blueprint("create", name)
