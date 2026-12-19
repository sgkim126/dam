"""Register installed commands from their module paths."""

import argparse
import importlib
import pkgutil
import sys

from . import commands
from .errors import DamError
from .store import Store


def parser():
    root = argparse.ArgumentParser(prog="dam", description="Manage Docker yards.")
    root.set_defaults(handler=None, help_parser=root)
    groups = {(): root}
    actions = {}
    for info in sorted(pkgutil.iter_modules(commands.__path__), key=lambda m: m.name):
        if "_" not in info.name or info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{commands.__name__}.{info.name}")
        if not hasattr(module, "configure"):
            continue
        parts = tuple(info.name.split("_"))
        for i, part in enumerate(parts):
            parent = parts[:i]
            if parent not in actions:
                actions[parent] = groups[parent].add_subparsers()
            key = parts[: i + 1]
            if key in groups:
                continue
            help_text = module.__doc__ if key == parts else None
            command = actions[parent].add_parser(
                part, description=help_text, help=help_text
            )
            command.set_defaults(help_parser=command)
            groups[key] = command
        module.configure(command)
        command.set_defaults(handler=module.run)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    if args.handler is None:
        args.help_parser.print_help()
        return 0
    try:
        return args.handler(args, Store()) or 0
    except DamError as error:
        print(f"dam: {error}", file=sys.stderr)
        return error.exit_code
    except (OSError, ValueError) as error:
        print(f"dam: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
