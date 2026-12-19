"""Sitemap parsing, including sitemap-index traversal.

A sitemap is remote, untrusted XML. The stdlib parser will happily expand an
entity bomb and will fetch external DTDs, so `lxml` is used with entity
resolution, DTD loading and network access all switched off explicitly. lxml is
already a dependency (BeautifulSoup uses it), so this costs nothing to install.

Traversal is bounded on purpose. A sitemap index can point at another index,
and a hostile or merely broken one can point at itself; `max_depth` and a seen
set make a cycle terminate instead of recursing until the process dies.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from app.core.logging import get_logger

logger = get_logger(__name__)

__all__ = ["SitemapEntry", "SitemapParseError", "parse_sitemap", "walk_sitemaps"]

SITEMAP_NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}

#: Entities off, no network, no huge trees. All three matter for remote XML.
_SAFE_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False
)

#: How many levels of sitemap-index nesting to follow. The sitemaps protocol
#: does not forbid deeper nesting, but real sites use one level and anything
#: deeper is far more likely to be a loop than a legitimate structure.
_MAX_DEPTH = 3


class SitemapParseError(ValueError):
    """The bytes handed in were not a usable sitemap."""


@dataclass(frozen=True, slots=True)
class SitemapEntry:
    """One `<url>` element."""

    loc: str
    lastmod: str | None
    #: Which sitemap file this entry came from, kept for provenance.
    source_sitemap: str


def _parse_xml(data: bytes, *, origin: str) -> etree._Element:
    try:
        # S320: the documented mitigation is _SAFE_PARSER above — entities,
        # DTD loading and network access are all disabled. The rule flags the
        # import site and cannot see the parser configuration.
        return etree.fromstring(data, _SAFE_PARSER)  # noqa: S320
    except etree.XMLSyntaxError as exc:
        raise SitemapParseError(f"{origin} is not well-formed XML: {exc}") from exc


def parse_sitemap(data: bytes, *, origin: str) -> tuple[list[SitemapEntry], list[str]]:
    """Parse one sitemap document.

    Returns `(url entries, child sitemap locations)`. A document is allowed to
    contain both; the protocol says it should not, but reading whichever
    elements are present is more useful than rejecting the file.
    """
    root = _parse_xml(data, origin=origin)

    entries: list[SitemapEntry] = []
    for node in root.findall("s:url", SITEMAP_NS):
        loc = node.findtext("s:loc", namespaces=SITEMAP_NS)
        if not loc or not loc.strip():
            continue
        lastmod = node.findtext("s:lastmod", namespaces=SITEMAP_NS)
        entries.append(
            SitemapEntry(
                loc=loc.strip(),
                lastmod=lastmod.strip() if lastmod and lastmod.strip() else None,
                source_sitemap=origin,
            )
        )

    children = [
        loc.strip()
        for node in root.findall("s:sitemap", SITEMAP_NS)
        if (loc := node.findtext("s:loc", namespaces=SITEMAP_NS)) and loc.strip()
    ]
    return entries, children


def walk_sitemaps(
    roots: Iterable[str],
    *,
    read: Callable[[str], bytes | None],
    max_depth: int = _MAX_DEPTH,
) -> list[SitemapEntry]:
    """Follow sitemap indexes breadth-first and return every URL entry found.

    `read` resolves a sitemap location to bytes and returns `None` when it
    cannot be retrieved — a 403, a missing local file. An unreadable sitemap is
    logged and skipped rather than aborting the walk, because one unreachable
    child must not discard the entries already gathered from its siblings.
    """
    seen: set[str] = set()
    entries: list[SitemapEntry] = []
    frontier: list[tuple[str, int]] = [(location, 0) for location in roots]

    while frontier:
        location, depth = frontier.pop(0)
        if location in seen:
            # A self-referencing or mutually-referencing index. Terminating is
            # the whole reason the seen set exists.
            continue
        seen.add(location)

        if depth > max_depth:
            logger.warning("sitemap_depth_exceeded", location=location, depth=depth)
            continue

        data = read(location)
        if data is None:
            logger.warning("sitemap_unreadable", location=location)
            continue

        try:
            found, children = parse_sitemap(data, origin=location)
        except SitemapParseError as exc:
            logger.warning("sitemap_unparseable", location=location, error=str(exc))
            continue

        entries.extend(found)
        frontier.extend((child, depth + 1) for child in children)

    return entries


def read_local(directory: Path) -> Callable[[str], bytes | None]:
    """A `read` implementation that resolves sitemap locations to local files.

    Used for sitemaps already captured on disk. The filename is taken from the
    last path segment only, and anything that is not a plain name is refused —
    a sitemap index is remote input, and `../../etc/passwd` in a `<loc>` must
    not become a file read.
    """

    def read(location: str) -> bytes | None:
        name = location.rstrip("/").rsplit("/", 1)[-1]
        if not name or name != Path(name).name or name.startswith("."):
            logger.warning("sitemap_rejected_name", location=location)
            return None
        candidate = directory / name
        if not candidate.is_file():
            return None
        return candidate.read_bytes()

    return read
