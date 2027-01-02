"""Fail closed before publishing a stable Windows builder under the wrong tag."""
from __future__ import annotations

import re
import sys
from builder_updater import __version__

_CORE = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
_STABLE = re.compile(r"v" + _CORE)
_PRE = re.compile(r"v" + _CORE + r"-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)")


def validate_release_ref(ref: str, version: str = __version__) -> str:
    """Classify a tag, checking exact version equality only for stable tags."""
    prefix = "refs/tags/v"
    if not ref.startswith("refs/tags/"):
        return "skip"
    if not ref.startswith(prefix):
        raise ValueError(f"Unsupported release ref: {ref}")
    tag = ref.removeprefix("refs/tags/")
    if _STABLE.fullmatch(tag):
        if tag[1:] != version:
            raise ValueError(f"Release tag {tag} does not match builder __version__={version}")
        return "stable"
    match = _PRE.fullmatch(tag)
    if match and all(not (part.isascii() and part.isdigit() and len(part) > 1 and part.startswith("0"))
                     for part in match.group(4).split(".")):
        return "prerelease"
    raise ValueError(f"Unsupported release tag: {tag}")


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: check_release_version.py <git-ref>", file=sys.stderr)
        return 2
    try:
        print(validate_release_ref(sys.argv[1]))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
