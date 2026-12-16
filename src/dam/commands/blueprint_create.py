"""Create an editable blueprint with optional home, sudo and local steps."""

import shutil


def configure(parser):
    parser.add_argument("name", metavar="BLUEPRINT_NAME")


def run(args, store):
    with store.registry_lock():
        path = store.blueprint_dir(args.name)
        path.mkdir(parents=True, mode=0o700)
        try:
            (path / "home").mkdir()
            for step in ("sudo", "local"):
                (path / f"{step}.sh").touch(mode=0o600)
        except BaseException:
            shutil.rmtree(path, ignore_errors=True)
            raise
    print(path)
