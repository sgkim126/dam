"""Delete an unused blueprint. For a symlink, remove only the link."""

import shutil

from .common import blueprint, reject_referenced_blueprint


def configure(parser):
    parser.add_argument("name", metavar="BLUEPRINT_NAME")


def run(args, store):
    # Check before creating the lock file, then recheck after acquiring the lock.
    store.check_delete_parent(store.blueprint_dir(args.name))
    with store.registry_lock():
        path = blueprint(store, args.name, follow_symlinks=False)
        store.check_delete_parent(path)
        reject_referenced_blueprint(store, args.name)
        if path.is_symlink():
            path.unlink()
        else:
            shutil.rmtree(path)
