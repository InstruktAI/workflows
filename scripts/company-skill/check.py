#!/usr/bin/env python3
"""Read-only validation for native and legacy company repositories."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from detect import DetectionError, RepoMode, resolve_repo, run_instrukt_commands  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from render import RenderError, plan, resolve_repository_name, resolve_slug  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I

NATIVE_CHECK_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("docs", "validate", "--no-todo-lookup"),
    ("docs", "units"),
    ("docs", "skills", "--validate"),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--mode", default="")
    parser.add_argument("--instrukt-bin", type=Path, default=None)
    parser.add_argument("--name", default="")
    parser.add_argument("--slug", default="")
    parser.add_argument("--repository", default="")
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        detected = resolve_repo(root, args.mode)
        if detected.mode is RepoMode.NATIVE:
            instrukt_bin = args.instrukt_bin.resolve() if args.instrukt_bin is not None else None
            with tempfile.TemporaryDirectory(prefix="instrukt-home-") as home:
                run_instrukt_commands(instrukt_bin, root, NATIVE_CHECK_COMMANDS, Path(home))
            print(f"validated native company repository '{detected.company_key}' without findings")
        else:
            if not args.name.strip():
                raise RenderError("--name is required for legacy repositories")
            slug = resolve_slug(args.slug, args.repository)
            _, version = plan(root, args.name, slug, resolve_repository_name(slug, args.repository))
            print(f"the documents of {slug} render without findings (plugin {version} if published now)")
    except (DetectionError, RenderError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
