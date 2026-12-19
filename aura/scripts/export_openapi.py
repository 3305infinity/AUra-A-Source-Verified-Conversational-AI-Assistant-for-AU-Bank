"""Export the OpenAPI document for the v1 API to a file.

The document is generated from the running application object, so it cannot
drift from the implementation the way a hand-written specification does. The
committed copy in `docs/openapi/v1.json` is what external integrators read; a
contract test re-generates it and fails if the committed copy is stale, which
is the only thing that keeps "generated docs match the real implementation"
true over time.

The widget boundary is enabled with a throwaway secret for the duration of the
export, because those routes are only mounted when it is configured and an
integrator needs to see them. The secret is local to this process, is never
written to the document, and is not a credential for anything.

Usage
-----
    .venv/Scripts/python.exe scripts/export_openapi.py            # write
    .venv/Scripts/python.exe scripts/export_openapi.py --check    # verify
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "apps" / "api"))
sys.path.insert(0, str(_ROOT))

OUTPUT = _ROOT / "docs" / "openapi" / "v1.json"

#: Not a secret. It exists so the widget routes are mounted during generation.
#: `Settings` refuses anything shorter than 32 characters.
_EXPORT_ONLY_WIDGET_SECRET = "openapi-export-only-not-a-real-secret"  # noqa: S105


def build_document() -> dict[str, Any]:
    from app.core.config import Settings
    from app.main import create_app

    settings = Settings(
        widget_session_secret=_EXPORT_ONLY_WIDGET_SECRET,
        environment="development",
    )
    app = create_app(settings=settings)
    document: dict[str, Any] = app.openapi()

    # FastAPI caches the document on the app; copy so a caller mutating the
    # result cannot corrupt a live application's schema.
    return json.loads(json.dumps(document))


def serialise(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero if the committed document is stale",
    )
    parser.add_argument("--out", type=Path, default=OUTPUT)
    args = parser.parse_args()

    rendered = serialise(build_document())

    if args.check:
        if not args.out.exists():
            print(f"{args.out} does not exist. Run this script without --check.", file=sys.stderr)
            raise SystemExit(1)
        if args.out.read_text(encoding="utf-8") != rendered:
            print(
                f"{args.out} is stale.\n"
                "The implemented routes no longer match the committed OpenAPI "
                "document. Regenerate it, read the diff, and decide whether the "
                "change is backward compatible before shipping it.",
                file=sys.stderr,
            )
            raise SystemExit(1)
        print(f"{args.out} matches the implementation.")
        return

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(rendered, encoding="utf-8")
    paths = len(json.loads(rendered)["paths"])
    print(f"wrote {args.out}  ({paths} paths)")


if __name__ == "__main__":
    main()
