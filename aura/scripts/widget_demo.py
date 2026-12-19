"""Set up a local widget demo against the real API and the real database.

What this does
--------------
1. Creates (or reuses) a demo tenant.
2. Registers a widget for it, allowing the local demo origin.
3. Loads a small **synthetic** corpus so the assistant has something to
   answer, because the real AU Bank corpus is empty.
4. Prints the widget id and the exact snippet to paste.

What the corpus is, stated plainly
----------------------------------
`tests/fixtures/answer_corpus.py` describes a bank that does not exist. It is
invented copy written to exercise retrieval, grounding, citation and conflict
detection. **Nothing this demo answers is an AU Bank fact**, and the demo page
says so above the fold. See `docs/evaluation.md` for why synthetic and real
results are never mixed.

Usage
-----
    .venv/Scripts/python.exe scripts/widget_demo.py --setup
    .venv/Scripts/python.exe scripts/widget_demo.py --serve

`--setup` writes to the development database. It is additive: it creates one
user, one widget and a handful of documents, and prints every id so they can
be removed again. It never deletes anything.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import http.server
import socketserver
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "apps" / "api"))
sys.path.insert(0, str(_ROOT))

DEMO_SUBJECT = "widget_demo_tenant"
DEMO_ISSUER = "https://demo.aura.local"
DEMO_ORIGIN = "http://localhost:4173"
DEMO_PORT = 4173
DEFAULT_API_PORT = 8000


async def setup(api_port: int) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from tests.fixtures.answer_corpus import MULTIPART_DOCUMENTS
    from tests.fixtures.loader import load_synthetic_corpus

    from app.core.config import get_settings
    from app.repositories.users import UserRepository
    from app.repositories.widgets import WidgetRepository
    from app.schemas.widget import WidgetAppearance

    settings = get_settings()
    if not settings.widget_enabled:
        print(
            "AURA_WIDGET_SESSION_SECRET is not set.\n"
            "The widget boundary is disabled and every widget route will 404.\n"
            "Set it in .env (32+ characters) and restart the API.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    engine = create_async_engine(settings.database_url)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    async with sessionmaker() as session:
        user = await UserRepository(session).get_or_create(DEMO_ISSUER, DEMO_SUBJECT)
        await session.commit()
        print(f"demo tenant      {user.id}")

        widgets = WidgetRepository(session)
        existing = await widgets.list_for_owner(user.id, limit=1, offset=0)
        if existing:
            widget = existing[0]
            print(f"widget (reused)  {widget.public_id}")
        else:
            widget = await widgets.create(
                owner_id=user.id,
                name="Local demo",
                allowed_origins=[DEMO_ORIGIN, "http://127.0.0.1:4173"],
                config=WidgetAppearance(
                    theme="auto",
                    accent_colour="#6d28d9",
                    assistant_name="AUra (demo)",
                    welcome_message=(
                        "This demo answers from invented documents, not from AU Bank."
                    ),
                    suggested_questions=[
                        "What is the annual fee?",
                        "What is my account balance?",
                        "Debit card ki annual fees kya hai?",
                    ],
                ).model_dump(mode="json"),
            )
            await session.commit()
            print(f"widget (created) {widget.public_id}")

        # Only load the corpus once; re-running would duplicate documents.
        from sqlalchemy import func, select

        from app.db.models import Document

        count = await session.scalar(
            select(func.count()).select_from(Document).where(Document.owner_id == user.id)
        )
        if count:
            print(f"corpus           {count} document(s) already present")
        else:
            corpus = await load_synthetic_corpus(
                session,
                settings,
                subject=DEMO_SUBJECT,
                issuer=DEMO_ISSUER,
                documents=MULTIPART_DOCUMENTS,
            )
            await session.commit()
            print(f"corpus           {len(corpus.document_ids)} synthetic document(s) loaded")

    await engine.dispose()

    examples = _ROOT / "packages" / "widget" / "examples"
    page = examples / "demo.html"
    page.write_text(_demo_page(widget.public_id, api_port), encoding="utf-8")
    print(f"demo page        {page}")

    # The same widget, on a host page written to break it. This is what the
    # browser isolation tests load; `plain-html.html` is the documentation
    # copy of it and keeps its placeholder id.
    hostile = examples / "demo-hostile.html"
    hostile.write_text(
        _hostile_page(widget.public_id, api_port).replace(
            "REPLACE_WITH_YOUR_WIDGET_ID", widget.public_id
        ),
        encoding="utf-8",
    )
    print(f"hostile page     {hostile}")
    print()
    print("Next:")
    print("  1. Start the API, from the repository root so .env is read:")
    print("       AURA_ANSWER_PROVIDER=extractive \\")
    print("         .venv/Scripts/python.exe -m uvicorn app.main:app \\")
    print(f"         --app-dir apps/api --port {api_port}")
    print("     AURA_ANSWER_PROVIDER defaults to 'disabled', which returns evidence")
    print("     but composes no answer. 'extractive' quotes the retrieved evidence")
    print("     and cites it; it needs no Bedrock credentials.")
    print("  2. Serve the page: .venv/Scripts/python.exe scripts/widget_demo.py --serve")
    print(f"  3. Open:           {DEMO_ORIGIN}/demo.html")


def _demo_page(widget_id: str, api_port: int) -> str:
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>AUra widget — local demo</title>
    <style>
      body {{
        font-family: system-ui, sans-serif;
        margin: 0;
        padding: 2.5rem 1.5rem;
        background: #fafafa;
        color: #18181b;
        line-height: 1.6;
      }}
      main {{ max-width: 44rem; margin: 0 auto; }}
      .warning {{
        border-left: 4px solid #b45309;
        background: #fffbeb;
        padding: 0.9rem 1.1rem;
        margin: 1.5rem 0;
        border-radius: 0 8px 8px 0;
      }}
      code {{ background: #f4f4f5; padding: 0.1rem 0.35rem; border-radius: 4px; }}
      h1 {{ margin-bottom: 0.2rem; }}
      .sub {{ color: #52525b; margin-top: 0; }}
    </style>
  </head>
  <body>
    <main>
      <h1>AUra widget — local demo</h1>
      <p class="sub">Running against the real API on <code>localhost:{api_port}</code>.</p>

      <div class="warning">
        <strong>These answers are not AU Bank facts.</strong>
        This demo is backed by a synthetic corpus describing a bank that does
        not exist. It demonstrates that retrieval, grounding, citation and
        abstention work end to end. No real AU Bank document has been indexed
        — the crawler is blocked by a WAF, and that is recorded in
        <code>docs/corpus.md</code>.
      </div>

      <p>Try these, and watch what changes:</p>
      <ul>
        <li><em>What is the annual fee?</em> — a grounded answer with a citation.</li>
        <li><em>What is my account balance?</em> — refused before retrieval runs.</li>
        <li><em>Debit card ki annual fees kya hai?</em> — answered in Hinglish.</li>
        <li><em>What is the capital of France?</em> — declined as out of scope.</li>
        <li><em>My OTP is 123456</em> — refused, and the OTP is never stored.</li>
      </ul>

      <p>
        The launcher is in the bottom-right corner. Everything it renders lives
        inside a shadow root, so nothing on this page can style it and it
        cannot style anything here.
      </p>
    </main>

    <script
      src="../dist/aura.js"
      data-aura-widget="{widget_id}"
      data-aura-api="http://localhost:{api_port}"
    ></script>
  </body>
</html>
"""


def _hostile_page(widget_id: str, api_port: int) -> str:
    """A host page written to break an un-isolated widget.

    Kept in sync with `examples/plain-html.html` by hand; that file is the
    documentation copy and keeps its placeholder id so it can be published.
    This one carries the real id so a browser can drive it.
    """
    source = (_ROOT / "packages" / "widget" / "examples" / "plain-html.html").read_text(
        encoding="utf-8"
    )
    return source.replace("http://localhost:8000", f"http://localhost:{api_port}").replace(
        "REPLACE_WITH_YOUR_WIDGET_ID", widget_id
    )


def serve() -> None:
    directory = _ROOT / "packages" / "widget" / "examples"
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    # The port is fixed because it is in the widget's registered origin
    # allowlist. A different port is a different origin and will be refused,
    # which is the origin check doing its job.
    with socketserver.TCPServer(("127.0.0.1", DEMO_PORT), handler) as httpd:
        print(f"Serving {directory} at {DEMO_ORIGIN}/demo.html  (Ctrl+C to stop)")
        httpd.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true", help="create the demo tenant and widget")
    parser.add_argument("--serve", action="store_true", help="serve the demo page")
    parser.add_argument(
        "--api-port",
        type=int,
        default=DEFAULT_API_PORT,
        help=f"port the API is listening on (default {DEFAULT_API_PORT})",
    )
    args = parser.parse_args()

    if args.setup:
        asyncio.run(setup(args.api_port))
    elif args.serve:
        serve()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
