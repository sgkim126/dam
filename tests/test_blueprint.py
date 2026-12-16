import errno
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from dam.cli import parser
from dam.commands.common import blueprint
from dam.errors import DamError, UsageError
from dam.model import new_yard
from dam.store import Store


class BlueprintTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.store.blueprint_dir("coding")
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def blueprint(self, *argv):
        args = parser().parse_args(["blueprint", *argv])
        args.handler(args, self.store)

    def register_yard(self, blueprint_name):
        state = new_yard("dev", blueprint_name, "alice", 501, "staff", 20)
        with self.store.registry_lock():
            self.store.save_object("yard", state, create=True)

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

    def test_list_includes_empty_directories_and_directory_links(self):
        self.path.mkdir(parents=True)
        target = self.store.root / "dotfiles"
        target.mkdir()
        link = self.store.blueprint_dir("alias")
        link.symlink_to(target)
        (self.path.parent / "file").touch()
        (self.path.parent / "broken").symlink_to("missing")
        (self.path.parent / "file-link").symlink_to("file")
        self.blueprint("list")
        self.assertEqual(self.output.getvalue(), "alias\ncoding\n")
        self.assertEqual(blueprint(self.store, "alias"), link)

    def test_list_validates_directory_and_link_names(self):
        parent = self.path.parent
        parent.mkdir()
        for name in ("Coding", ".hidden", "bad name", "my-tools"):
            (parent / name).mkdir()
        (parent / "alias").symlink_to("Coding")
        (parent / "BadAlias").symlink_to("my-tools")
        self.blueprint("list")
        self.assertEqual(self.output.getvalue(), "alias\nmy-tools\n")

    def test_list_skips_inaccessible_link(self):
        self.path.mkdir(parents=True)
        link = self.store.blueprint_dir("alias")
        link.symlink_to(self.path)
        is_dir = Path.is_dir

        def check(path):
            if path == link:
                raise PermissionError
            return is_dir(path)

        with mock.patch.object(Path, "is_dir", check):
            self.blueprint("list")
        self.assertEqual(self.output.getvalue(), "coding\n")

    def test_delete_unlinks_blueprint_and_preserves_host_files(self):
        target = self.store.root / "dotfiles"
        target.mkdir()
        config = target / ".gitconfig"
        config.write_text("host settings")
        self.path.parent.mkdir()
        self.path.symlink_to(target)
        self.blueprint("delete", "coding")
        self.assertFalse(self.path.is_symlink())
        self.assertEqual(config.read_text(), "host settings")

        self.path.mkdir()
        (self.path / "home").symlink_to(target)
        (self.path / "local.sh").symlink_to(config)
        self.blueprint("delete", "coding")
        self.assertFalse(self.path.exists())
        self.assertEqual(config.read_text(), "host settings")

    def test_delete_unlinks_a_broken_blueprint(self):
        self.path.parent.mkdir()
        self.path.symlink_to("offline")
        self.blueprint("delete", "coding")
        self.assertFalse(self.path.is_symlink())

    def test_delete_protects_blueprint_referenced_through_link(self):
        self.path.mkdir(parents=True)
        alias = self.store.blueprint_dir("alias")
        alias.symlink_to("middle")
        self.store.blueprint_dir("middle").symlink_to("coding")
        self.register_yard("alias")
        for name in ("coding", "middle", "alias"):
            with self.subTest(name=name), self.assertRaisesRegex(DamError, "dev"):
                self.blueprint("delete", name)
        self.assertTrue(alias.is_symlink())
        self.assertTrue(self.path.is_dir())
        unused = self.store.blueprint_dir("unused")
        unused.symlink_to("coding")
        self.blueprint("delete", "unused")
        self.assertFalse(unused.is_symlink())
        self.assertTrue(alias.is_dir())

    def test_delete_protects_directory_before_external_link(self):
        self.path.mkdir(parents=True)
        project = self.store.root / "dotfiles" / "project"
        project.mkdir(parents=True)
        (self.path / "home").symlink_to(project.parent)
        alias = self.store.blueprint_dir("alias")
        alias.symlink_to("coding/home/project")
        self.register_yard("alias")
        with self.assertRaisesRegex(DamError, "used by yard: dev"):
            self.blueprint("delete", "coding")
        self.assertTrue(alias.samefile(project))

    def test_delete_protects_intermediate_link_and_its_target(self):
        home = self.path / "home"
        home.mkdir(parents=True)
        self.store.blueprint_dir("middle").symlink_to("coding")
        alias = self.store.blueprint_dir("alias")
        alias.symlink_to("middle/home")
        self.register_yard("alias")
        unused = self.store.blueprint_dir("unused")
        unused.symlink_to(home)
        self.blueprint("delete", "unused")
        self.assertFalse(unused.is_symlink())
        for name in ("coding", "middle"):
            with self.subTest(name=name), self.assertRaisesRegex(DamError, "dev"):
                self.blueprint("delete", name)
        self.assertTrue(alias.samefile(home))

    def test_broken_reference_protects_existing_parent(self):
        self.path.mkdir(parents=True)
        alias = self.store.blueprint_dir("alias")
        alias.symlink_to("coding/missing/home")
        self.register_yard("alias")
        with self.assertRaisesRegex(DamError, "used by yard: dev"):
            self.blueprint("delete", "coding")
        self.assertTrue(self.path.is_dir())

    def test_missing_parent_does_not_block_unrelated_delete(self):
        self.path.mkdir(parents=True)
        alias = self.store.blueprint_dir("alias")
        alias.symlink_to("missing-parent/home")
        self.register_yard("alias")
        self.blueprint("delete", "coding")
        self.assertFalse(self.path.exists())
        self.assertTrue(alias.is_symlink())

    def test_regular_file_stops_reference_traversal(self):
        self.path.parent.mkdir()
        (self.path.parent / "file").touch()
        alias = self.store.blueprint_dir("alias")
        self.register_yard("alias")
        for target in ("file/home", "file/../coding"):
            with self.subTest(target=target):
                self.path.mkdir(exist_ok=True)
                alias.unlink(missing_ok=True)
                alias.symlink_to(target)
                with self.assertRaisesRegex(DamError, "used by yard: dev"):
                    self.blueprint("delete", "alias")
                self.blueprint("delete", "coding")
                self.assertFalse(self.path.exists())
                self.assertTrue(alias.is_symlink())

    def test_delete_rejects_linked_root_before_preparing_lock(self):
        target = self.store.root / "external"
        directory = target / "blueprints" / "coding"
        directory.mkdir(parents=True)
        target.chmod(0o755)
        self.store = Store(self.store.root / ".dam")
        self.store.root.symlink_to(target)
        with self.assertRaisesRegex(DamError, "symlink"):
            self.blueprint("delete", "coding")
        self.assertEqual(target.stat().st_mode & 0o777, 0o755)
        self.assertFalse((target / ".registry.lock").exists())
        self.assertTrue(directory.is_dir())

    def test_linked_blueprints_directory_allows_reads_but_protects_children(self):
        target = self.store.root / "dotfiles"
        (target / "coding").mkdir(parents=True)
        self.path.parent.symlink_to(target)
        self.blueprint("list")
        self.assertEqual(self.output.getvalue(), "coding\n")
        with self.assertRaises(DamError):
            self.blueprint("delete", "coding")
        self.assertFalse((self.store.root / ".registry.lock").exists())
        self.assertTrue(self.path.parent.is_symlink())
        self.assertTrue((target / "coding").is_dir())

    def test_unreadable_registration_blocks_blueprint_delete(self):
        self.path.mkdir(parents=True)
        record = self.store.object_path("yard", "dev")
        record.parent.mkdir(parents=True)
        record.symlink_to("missing")
        with self.assertRaises(DamError):
            self.blueprint("delete", "coding")
        self.assertTrue(self.path.is_dir())
        self.assertTrue(record.is_symlink())

    def test_delete_protects_referenced_blueprints(self):
        self.path.mkdir(parents=True)
        script = self.path / "local.sh"
        script.write_text("echo keep")
        self.register_yard("coding")
        with self.assertRaisesRegex(DamError, "used by yard"):
            self.blueprint("delete", "coding")
        for name in ("Coding", "coDing"):
            with self.subTest(name=name):
                with self.assertRaises(UsageError):
                    self.blueprint("delete", name)
                self.assertEqual(script.read_text(), "echo keep")
        with self.store.registry_lock():
            self.store.delete_object("yard", "dev")
        self.blueprint("delete", "coding")
        self.assertFalse(self.path.exists())

    def test_delete_distinguishes_case_variants_by_filesystem_identity(self):
        self.path.mkdir(parents=True)
        variant = self.path.with_name("Coding")
        variant.mkdir(exist_ok=True)
        script = variant / "local.sh"
        script.write_text("echo keep")
        self.store.blueprint_dir("alias").symlink_to(variant)
        self.register_yard("alias")
        if variant.samefile(self.path):
            with self.assertRaisesRegex(DamError, "used by yard"):
                self.blueprint("delete", "coding")
        else:
            self.blueprint("delete", "coding")
            self.assertFalse(self.path.exists())
        self.assertEqual(script.read_text(), "echo keep")
