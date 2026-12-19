"""URL discovery: sitemaps, page links, classification and the inventory.

Discovery answers "what exists and is any of it worth having?". It is kept
separate from crawling because the two need opposite permissions: the fetcher
refuses any URL that is not already on the operator's allowlist, which is
correct for ingestion and useless for discovery — you cannot allowlist a page
before you know it exists.

Nothing in this package fetches a page or grants permission to fetch one.
"""

from app.services.ingestion.discovery.classify import (
    CATEGORY_RULES,
    EXCLUSION_RULES,
    MUST_INCLUDE,
    Classification,
    classify_path,
    classify_url,
    path_of,
    priority_for,
)
from app.services.ingestion.discovery.inventory import (
    DiscoveryReport,
    sync_links,
    sync_sitemap_entries,
    sync_sitemaps_from_disk,
)
from app.services.ingestion.discovery.links import DiscoveredLink, extract_links
from app.services.ingestion.discovery.sitemap import (
    SitemapEntry,
    SitemapParseError,
    parse_sitemap,
    read_local,
    walk_sitemaps,
)

__all__ = [
    "CATEGORY_RULES",
    "EXCLUSION_RULES",
    "MUST_INCLUDE",
    "Classification",
    "DiscoveredLink",
    "DiscoveryReport",
    "SitemapEntry",
    "SitemapParseError",
    "classify_path",
    "classify_url",
    "extract_links",
    "parse_sitemap",
    "path_of",
    "priority_for",
    "read_local",
    "sync_links",
    "sync_sitemap_entries",
    "sync_sitemaps_from_disk",
    "walk_sitemaps",
]
