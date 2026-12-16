"""List registered blueprints."""

from ..errors import UsageError
from ..model import validate_name


def configure(parser):
    pass


def run(args, store):
    parent = store.root / "blueprints"
    if parent.is_dir():
        for path in sorted(parent.iterdir()):
            try:
                validate_name(path.name, "blueprint")
                is_directory = path.is_dir()
            except UsageError:
                continue
            except OSError:
                if path.is_symlink():
                    continue
                raise
            if is_directory:
                print(path.name)
