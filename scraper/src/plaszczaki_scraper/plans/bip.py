"""Best-effort BIP/geoportal fallback for gminas without a published plan service.

Many gminas register their MPZP/POG data set in EZiUDP but publish no WMS, WFS
or ATOM endpoint (see ``config/plans.json`` entries with empty ``services``).
For those the only public evidence is the gmina BIP or its own website. This
module reads an explicitly curated list of such pages and extracts the planning
links they contain.

Intended integration (deliberately not wired into ``enrich.py`` or the CLI yet)::

    from plaszczaki_scraper.plans.bip import (
        discover_bip,
        filter_bip_links,
        load_bip_sources,
    )

    sources = load_bip_sources()
    with httpx.Client() as client:
        for source in sources:
            result = discover_bip(client, source)
            logger.info(
                "%s: %s (%s)", source.gmina, result.diagnostic.status, result.diagnostic.reason
            )
            links = filter_bip_links(result.links, kind="pog", limit=20)

The output is **coverage/declared only**. A link proves that the gmina has
published or is preparing an act; it does not identify the zones covering a
parcel and it never yields a buildability ratio. Nothing here infers
``buildable_pct``, zone symbols or plan boundaries.

Some BIPs (for example the ``bip.malopolska.pl`` Angular SPA) render their
content only in the browser. A source marked ``render: true`` is retried with
the project's stealth Chromium when the plain HTTP page has no planning links;
rendering is best effort and requires an installed Chromium.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urldefrag, urljoin, urlsplit

import httpx
from lxml import etree  # ty: ignore[missing-module-member]
from lxml import html as lxml_html

from plaszczaki_scraper.config import ConfigError, load_json_config
from plaszczaki_scraper.http import FetchError, HttpClient, user_agent
from plaszczaki_scraper.ratelimit import HostRateLimiter

logger = logging.getLogger(__name__)

BIP_SOURCES_RELATIVE_PATH = Path("config") / "plan_bip_sources.json"

DEFAULT_TIMEOUT = 30.0
DEFAULT_RENDER_TIMEOUT = 45.0
# The browser is given time to finish the client-side render (Angular/Vue/React
# BIPs often fill the document only after their API calls settle).
DEFAULT_RENDER_WAIT_MS = 2_000
DEFAULT_LIMIT = 50

Renderer = Callable[..., str]

BipSourceKind = Literal["mpzp", "pog", "both"]
BipPlanKind = Literal["mpzp", "pog"]
BipProvider = Literal["bip", "geoportal"]
DiagnosticStatus = Literal["ok", "empty", "error"]

BIP_SOURCE_KINDS = frozenset({"mpzp", "pog", "both"})
BIP_PROVIDERS = frozenset({"bip", "geoportal"})

_TERYT_RE = re.compile(r"^\d{6}$")
_HTTP_SCHEMES = frozenset({"http", "https"})

# Recognised on diacritic-folded, case-folded text so every Polish inflection of
# "miejscowy plan zagospodarowania przestrzennego" is covered by one pattern.
_PLANNING_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bmiejscow\w*\s+plan\w*\s+zagospodarowania\s+przestrzennego\b",
        r"\bplan\w*\s+zagospodarowania\s+przestrzennego\b",
        r"\bplan\w*\s+miejscow\w*\b",
        r"\bmpzp\b",
        r"\bplan\w*\s+ogoln\w*\b",
        r"\bpog\b",
        r"\bprojekt\w*\s+planu\b",
        r"\bzmian\w*\s+planu\b",
    )
)

_MPZP_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bmpzp\b"),
    re.compile(r"\bmiejscow\w*\s+plan"),
    re.compile(r"\bplan\w*\s+miejscow"),
)
_POG_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bpog\b"),
    re.compile(r"\bplan\w*\s+ogoln"),
)

# Ordered: the first matching label wins.
_STATUS_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("archiwalny", re.compile(r"\barchiwaln|nieaktualn")),
    ("projekt", re.compile(r"\bprojekt|wyloz|konsultacj")),
    ("w sporządzeniu", re.compile(r"w\s+sporzadzeniu|przystapien|przystapil")),
    ("obowiązujący", re.compile(r"obowiazujac")),
    ("uchwalony", re.compile(r"uchwalon")),
    ("zmiana", re.compile(r"\bzmian")),
)
_STALE_STATUSES = frozenset({"archiwalny"})

_UCHWALA_RE = re.compile(
    r"uchwa[łl]\w*\s*(?:nr\.?\s*)?([A-Za-z0-9]+(?:\s*/\s*[A-Za-z0-9]+){1,2})",
    re.IGNORECASE,
)

_MONTHS = {
    "stycznia": 1,
    "lutego": 2,
    "marca": 3,
    "kwietnia": 4,
    "maja": 5,
    "czerwca": 6,
    "lipca": 7,
    "sierpnia": 8,
    "wrzesnia": 9,
    "pazdziernika": 10,
    "listopada": 11,
    "grudnia": 12,
}

_GENERIC_TITLES = frozenset(
    {
        "pobierz",
        "pobierz plik",
        "pobierz pdf",
        "czytaj",
        "czytaj dalej",
        "czytaj wiecej",
        "zobacz",
        "wiecej",
        "link",
        "pdf",
        "otworz",
        "otworz plik",
        "dokument",
        "plik",
    }
)


@dataclass(frozen=True, slots=True)
class BipSource:
    """One curated planning page for a gmina.

    ``render`` marks a JavaScript-only page: when a plain HTTP fetch yields no
    planning links the page is retried through the stealth browser. Rendering
    is best effort and requires an installed Chromium.
    """

    teryt: str
    gmina: str
    kind: BipSourceKind
    url: str
    provider: BipProvider
    notes: str = ""
    render: bool = False


@dataclass(frozen=True, slots=True)
class BipPlanLink:
    """A planning link found on a BIP page.

    ``kind`` is derived from the link text only (declared, never inferred from
    geography or zone data). ``status_text`` is a coarse label such as
    ``"projekt"`` or ``"obowiązujący"``.
    """

    title: str
    url: str
    uchwala: str | None = None
    kind: BipPlanKind | None = None
    status_text: str | None = None
    published_date: str | None = None
    is_pdf: bool = False


@dataclass(frozen=True, slots=True)
class BipDiagnostic:
    """Why a discovery run returned what it did."""

    status: DiagnosticStatus
    reason: str
    url: str
    http_status: int | None = None
    links_found: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass(frozen=True, slots=True)
class BipDiscovery:
    """A discovery result with its diagnostic attached."""

    source: BipSource
    diagnostic: BipDiagnostic
    links: tuple[BipPlanLink, ...] = field(default_factory=tuple)


def load_bip_sources(
    path: Path | None = None,
    *,
    root: Path | None = None,
) -> list[BipSource]:
    """Load and strictly validate ``config/plan_bip_sources.json``.

    ``root`` may name the repository root, the ``scraper`` directory or the
    config directory itself, matching :func:`load_json_config`.
    """
    if path is None:
        payload = load_json_config(BIP_SOURCES_RELATIVE_PATH, root=root)
    else:
        resolved = Path(path).expanduser().resolve()
        if resolved.is_dir():
            payload = load_json_config(BIP_SOURCES_RELATIVE_PATH, root=resolved)
        else:
            payload = load_json_config(Path(resolved.name), root=resolved.parent)
    return parse_bip_sources(payload)


def parse_bip_sources(payload: dict[str, Any]) -> list[BipSource]:
    """Validate a decoded ``plan_bip_sources.json`` payload."""
    if not isinstance(payload, dict):
        raise ConfigError("BIP sources config must be a JSON object")

    unknown = set(payload) - {"schema_version", "notes", "sources"}
    if unknown:
        raise ConfigError(f"Unknown keys in BIP sources config: {sorted(unknown)}")

    schema_version = payload.get("schema_version", 1)
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        raise ConfigError("schema_version must be an integer")
    if schema_version != 1:
        raise ConfigError(f"unsupported BIP sources schema_version: {schema_version}")

    notes = payload.get("notes", "")
    if isinstance(notes, list):
        if not all(isinstance(item, str) for item in notes):
            raise ConfigError("notes must be a string or an array of strings")
    elif not isinstance(notes, str):
        raise ConfigError("notes must be a string or an array of strings")

    raw_sources = payload.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ConfigError("'sources' must be a non-empty array")

    sources: list[BipSource] = []
    seen: set[tuple[str, str]] = set()
    for index, raw in enumerate(raw_sources):
        source = _parse_source(raw, index)
        key = (source.teryt, source.url)
        if key in seen:
            raise ConfigError(f"duplicate BIP source for teryt {source.teryt}: {source.url}")
        seen.add(key)
        sources.append(source)
    return sources


def _parse_source(raw: Any, index: int) -> BipSource:
    context = f"sources[{index}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{context} must be an object")

    unknown = set(raw) - {"teryt", "gmina", "kind", "url", "provider", "notes", "render"}
    if unknown:
        raise ConfigError(f"Unknown keys in {context}: {sorted(unknown)}")

    teryt = _require_string(raw, "teryt", context)
    if not _TERYT_RE.match(teryt):
        raise ConfigError(f"{context}.teryt must be a 6-digit gmina TERYT")

    gmina = _require_string(raw, "gmina", context)

    kind = _require_string(raw, "kind", context)
    if kind not in BIP_SOURCE_KINDS:
        raise ConfigError(f"{context}.kind must be one of {sorted(BIP_SOURCE_KINDS)}")

    provider = _require_string(raw, "provider", context)
    if provider not in BIP_PROVIDERS:
        raise ConfigError(f"{context}.provider must be one of {sorted(BIP_PROVIDERS)}")

    url = _require_string(raw, "url", context)
    parts = urlsplit(url)
    if parts.scheme not in _HTTP_SCHEMES or not parts.netloc:
        raise ConfigError(f"{context}.url must be an http(s) URL")

    notes = raw.get("notes", "")
    if not isinstance(notes, str):
        raise ConfigError(f"{context}.notes must be a string")

    render = raw.get("render", False)
    if not isinstance(render, bool):
        raise ConfigError(f"{context}.render must be a boolean")

    return BipSource(
        teryt=teryt,
        gmina=gmina,
        kind=cast(BipSourceKind, kind),
        url=url,
        provider=cast(BipProvider, provider),
        notes=notes.strip(),
        render=render,
    )


def _require_string(payload: dict[str, Any], key: str, context: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{context}.{key} must be a non-empty string")
    return value.strip()


def fetch_rendered_html(url: str, *, timeout: float = DEFAULT_RENDER_TIMEOUT) -> str:
    """Render ``url`` with the project's stealth Chromium and return its HTML.

    This is the default renderer for JavaScript-only BIPs. It is deliberately
    lazy: the browser is launched only when a caller (or a source marked
    ``render``) actually needs it. Browser rendering is best effort: it needs
    an installed Chromium and still may return an empty shell when the page
    waits on a login or a backend that is down.

    Raises :class:`~plaszczaki_scraper.http.FetchError` when the render fails
    or the page answers with a non-2xx status.
    """
    client = HttpClient(
        rps=1.0,
        timeout=timeout,
        fetch_mode="stealth",
        browser_wait_ms=DEFAULT_RENDER_WAIT_MS,
    )
    try:
        response = client.get(url)
    finally:
        client.close()

    status = int(getattr(response, "status", 0) or 0)
    if not 200 <= status < 300:
        raise FetchError(f"HTTP {status} for {url}")

    html = getattr(response, "html_content", None)
    if isinstance(html, str) and html.strip():
        return html

    body = getattr(response, "body", b"")
    if isinstance(body, bytes):
        return body.decode(getattr(response, "encoding", None) or "utf-8", "replace")
    return ""


def discover_bip(
    client: httpx.Client,
    source: BipSource,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    renderer: Renderer | None = None,
    auto_render: bool = False,
    render_timeout: float = DEFAULT_RENDER_TIMEOUT,
) -> BipDiscovery:
    """Fetch one curated page and extract its planning links.

    A plain HTTP fetch always runs first. When it yields no planning links and
    either ``source.render`` or ``auto_render`` is set, the page is rendered
    with ``renderer`` (default :func:`fetch_rendered_html`) and parsed again.
    The renderer is injected in tests, so no browser is launched there.
    """
    result = _diagnose(client, source, timeout=timeout, limiter=limiter, rps=rps)
    if not result.links and (source.render or auto_render):
        result = _diagnose_rendered(
            source,
            timeout=render_timeout,
            renderer=renderer or fetch_rendered_html,
        )
    return BipDiscovery(
        source=source,
        diagnostic=result.diagnostic,
        links=tuple(result.links),
    )


def discover_plan_links(
    client: httpx.Client,
    source: BipSource,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    renderer: Renderer | None = None,
    auto_render: bool = False,
    render_timeout: float = DEFAULT_RENDER_TIMEOUT,
) -> list[BipPlanLink]:
    """Return every planning link found on ``source`` (empty on any failure)."""
    return list(
        discover_bip(
            client,
            source,
            timeout=timeout,
            limiter=limiter,
            rps=rps,
            renderer=renderer,
            auto_render=auto_render,
            render_timeout=render_timeout,
        ).links,
    )


def diagnose_bip(
    client: httpx.Client,
    source: BipSource,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    renderer: Renderer | None = None,
    auto_render: bool = False,
    render_timeout: float = DEFAULT_RENDER_TIMEOUT,
) -> BipDiagnostic:
    """Return the fetch/parse diagnostic without exposing the links."""
    return discover_bip(
        client,
        source,
        timeout=timeout,
        limiter=limiter,
        rps=rps,
        renderer=renderer,
        auto_render=auto_render,
        render_timeout=render_timeout,
    ).diagnostic


def resolve_bip_plans(
    client: httpx.Client,
    source: BipSource,
    *,
    kind: BipSourceKind,
    limit: int = DEFAULT_LIMIT,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    include_unclassified: bool = True,
    renderer: Renderer | None = None,
    auto_render: bool = False,
    render_timeout: float = DEFAULT_RENDER_TIMEOUT,
) -> list[BipPlanLink]:
    """Return links for the requested plan family, stale entries removed.

    ``kind="both"`` keeps every link. A requested family keeps links declared as
    that family plus, when ``include_unclassified`` is true, links whose title
    does not name a family. Links declared as the other family are dropped.
    A source curated for one family answers only that family (and ``"both"``).
    """
    if kind not in BIP_SOURCE_KINDS:
        raise ValueError(f"unsupported plan kind: {kind!r}")
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if kind != "both" and source.kind != "both" and source.kind != kind:
        return []

    links = discover_plan_links(
        client,
        source,
        timeout=timeout,
        limiter=limiter,
        rps=rps,
        renderer=renderer,
        auto_render=auto_render,
        render_timeout=render_timeout,
    )
    return filter_bip_links(
        links,
        kind=kind,
        limit=limit,
        include_unclassified=include_unclassified,
    )


def filter_bip_links(
    links: list[BipPlanLink] | tuple[BipPlanLink, ...],
    *,
    kind: BipSourceKind,
    limit: int = DEFAULT_LIMIT,
    include_unclassified: bool = True,
) -> list[BipPlanLink]:
    """Filter already-discovered links by declared family and staleness.

    This is the pure half of :func:`resolve_bip_plans`; callers that already have
    a :class:`BipDiscovery` can reuse its links without fetching the page twice.
    Page order is preserved and ``limit`` is applied last.
    """
    if kind not in BIP_SOURCE_KINDS:
        raise ValueError(f"unsupported plan kind: {kind!r}")
    if limit < 1:
        raise ValueError("limit must be at least 1")

    selected: list[BipPlanLink] = []
    for link in links:
        if link.status_text in _STALE_STATUSES:
            continue
        if kind != "both" and link.kind is not None and link.kind != kind:
            continue
        if kind != "both" and link.kind is None and not include_unclassified:
            continue
        selected.append(link)
    return selected[:limit]


@dataclass(frozen=True, slots=True)
class _Diagnosed:
    links: list[BipPlanLink]
    diagnostic: BipDiagnostic


def _diagnose(
    client: httpx.Client,
    source: BipSource,
    *,
    timeout: float,
    limiter: HostRateLimiter | None,
    rps: float | None,
) -> _Diagnosed:
    response = _get(client, source.url, timeout=timeout, limiter=limiter, rps=rps)
    if isinstance(response, BipDiagnostic):
        return _Diagnosed([], response)

    body = response.content
    if not body.strip():
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="empty",
                reason="empty response body",
                url=str(response.url),
                http_status=response.status_code,
            ),
        )

    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "application/pdf":
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="error",
                reason="URL returned a PDF, not an HTML page",
                url=str(response.url),
                http_status=response.status_code,
            ),
        )

    document = _parse_html(body, encoding=response.charset_encoding)
    if document is None:
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="error",
                reason="HTML could not be parsed",
                url=str(response.url),
                http_status=response.status_code,
            ),
        )

    links = _links_from_document(document, base_url=str(response.url))
    if not links:
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="empty",
                reason="no planning links found",
                url=str(response.url),
                http_status=response.status_code,
            ),
        )

    logger.debug("found %d planning link(s) on %s", len(links), response.url)
    return _Diagnosed(
        links,
        BipDiagnostic(
            status="ok",
            reason=f"{len(links)} planning link(s) found",
            url=str(response.url),
            http_status=response.status_code,
            links_found=len(links),
        ),
    )


def _diagnose_rendered(
    source: BipSource,
    *,
    timeout: float,
    renderer: Renderer,
) -> _Diagnosed:
    """Parse the HTML produced by ``renderer`` for a JavaScript-only page."""
    try:
        rendered = renderer(source.url, timeout=timeout)
    except Exception as exc:
        # Rendering is a fallback: a missing browser, a browser timeout or a
        # WAF rejection must degrade to a diagnostic, never escape the caller.
        logger.warning("browser render failed for %s: %s", source.url, exc)
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="error",
                reason=f"render failed: {exc.__class__.__name__}",
                url=source.url,
            ),
        )

    if isinstance(rendered, bytes):
        body = rendered
        encoding: str | None = None
    elif isinstance(rendered, str):
        body = rendered.encode("utf-8")
        encoding = "utf-8"
    else:
        body = b""
        encoding = None

    if not body.strip():
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="empty",
                reason="renderer returned no HTML",
                url=source.url,
            ),
        )

    document = _parse_html(body, encoding=encoding)
    if document is None:
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="error",
                reason="rendered HTML could not be parsed",
                url=source.url,
            ),
        )

    links = _links_from_document(document, base_url=source.url)
    if not links:
        return _Diagnosed(
            [],
            BipDiagnostic(
                status="empty",
                reason="no planning links found in rendered HTML",
                url=source.url,
            ),
        )

    logger.debug("found %d planning link(s) in rendered HTML for %s", len(links), source.url)
    return _Diagnosed(
        links,
        BipDiagnostic(
            status="ok",
            reason=f"{len(links)} planning link(s) found in rendered HTML",
            url=source.url,
            links_found=len(links),
        ),
    )


def _get(
    client: httpx.Client,
    url: str,
    *,
    timeout: float,
    limiter: HostRateLimiter | None,
    rps: float | None,
) -> httpx.Response | BipDiagnostic:
    if limiter is not None:
        limiter.wait(url, rps)
    headers = {
        "User-Agent": user_agent(),
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.5",
    }
    try:
        response = client.get(
            url,
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
        )
    except httpx.HTTPError as exc:
        return BipDiagnostic(
            status="error",
            reason=f"fetch failed: {exc.__class__.__name__}",
            url=url,
        )

    if not 200 <= response.status_code < 300:
        return BipDiagnostic(
            status="error",
            reason=f"HTTP {response.status_code}",
            url=str(response.url),
            http_status=response.status_code,
        )
    return response


def _parse_html(body: bytes, *, encoding: str | None = None) -> Any:
    try:
        text = body.decode(_html_encoding(body, encoding), errors="replace")
        return lxml_html.document_fromstring(text)
    except LookupError, ValueError, etree.ParserError:
        return None


def _html_encoding(body: bytes, declared: str | None) -> str:
    """Pick a decoding for a Polish municipal page.

    The HTTP header wins, then the document's own ``<meta charset>``. Without
    either, UTF-8 is the modern default; legacy BIPs often serve windows-1250,
    which is the fallback after a failed UTF-8 decode.
    """
    if declared:
        return declared
    meta = re.search(
        rb"<meta[^>]+charset\s*=\s*[\"']?\s*([A-Za-z0-9_.:-]+)",
        body[:4096],
        re.IGNORECASE,
    )
    if meta is not None:
        return meta.group(1).decode("ascii", "ignore")
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        return "cp1250"
    return "utf-8"


def _links_from_document(document: Any, *, base_url: str) -> list[BipPlanLink]:
    links: dict[str, BipPlanLink] = {}
    for anchor in document.iter("a"):
        link = _link_from_anchor(anchor, base_url=base_url)
        if link is None:
            continue
        existing = links.get(link.url)
        if existing is None or (
            _is_generic_title(existing.title) and not _is_generic_title(link.title)
        ):
            links[link.url] = link
    return list(links.values())


def _link_from_anchor(anchor: Any, *, base_url: str) -> BipPlanLink | None:
    href = anchor.get("href")
    if not isinstance(href, str):
        return None
    href = href.strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None

    resolved = urljoin(base_url, href)
    resolved, _ = urldefrag(resolved)
    parts = urlsplit(resolved)
    if parts.scheme not in _HTTP_SCHEMES or not parts.netloc:
        return None

    context = _context_text(anchor)
    folded = _fold(context)
    if not _is_planning_text(folded):
        return None

    title = _title(anchor, context)
    if not title:
        return None

    return BipPlanLink(
        title=title,
        url=resolved,
        uchwala=_uchwala(context),
        kind=_link_kind(folded),
        status_text=_status(folded),
        published_date=_published_date(context),
        is_pdf=parts.path.casefold().endswith(".pdf"),
    )


def _is_planning_text(folded: str) -> bool:
    if any(pattern.search(folded) for pattern in _PLANNING_PATTERNS):
        return True
    # "uchwała" alone is too common on a BIP (budget, fees), so require a
    # planning word in the same row.
    return "uchwal" in folded and ("plan" in folded or "przestrz" in folded)


def _link_kind(folded: str) -> BipPlanKind | None:
    has_mpzp = any(pattern.search(folded) for pattern in _MPZP_MARKERS)
    has_pog = any(pattern.search(folded) for pattern in _POG_MARKERS)
    if has_mpzp == has_pog:
        return None
    return "mpzp" if has_mpzp else "pog"


def _status(folded: str) -> str | None:
    for label, pattern in _STATUS_RULES:
        if pattern.search(folded):
            return label
    return None


def _uchwala(text: str) -> str | None:
    match = _UCHWALA_RE.search(text)
    if match is None:
        return None
    return re.sub(r"\s*/\s*", "/", match.group(1)).strip()


def _published_date(text: str) -> str | None:
    folded = _fold(text)
    iso = re.search(r"\b(19\d{2}|20\d{2})-(\d{1,2})-(\d{1,2})\b", folded)
    if iso is not None:
        return _safe_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))

    dmy = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](19\d{2}|20\d{2})\b", folded)
    if dmy is not None:
        return _safe_date(int(dmy.group(3)), int(dmy.group(2)), int(dmy.group(1)))

    month_match = re.search(
        r"\b(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\s+(19\d{2}|20\d{2})\b",
        folded,
    )
    if month_match is not None:
        return _safe_date(
            int(month_match.group(3)),
            _MONTHS[month_match.group(2)],
            int(month_match.group(1)),
        )
    return None


def _safe_date(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _context_text(anchor: Any) -> str:
    parts = [anchor.text_content(), anchor.get("title") or ""]
    node = anchor.getparent()
    depth = 0
    while node is not None and depth < 4:
        tag = node.tag if isinstance(node.tag, str) else ""
        if tag in {"body", "html"}:
            break
        if tag in {"li", "tr", "p", "dd", "dt"}:
            parts.append(node.text_content())
            break
        if tag in {"div", "section"} and len(node.findall(".//a")) <= 4:
            parts.append(node.text_content())
            break
        node = node.getparent()
        depth += 1
    return _collapse(" ".join(part for part in parts if part))[:600]


def _title(anchor: Any, context: str) -> str:
    title = _collapse(anchor.text_content())
    if not title or _is_generic_title(title):
        title = context[:200]
    return title[:300].strip()


def _is_generic_title(title: str) -> bool:
    return _fold(title) in _GENERIC_TITLES


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _fold(text: str) -> str:
    """Case- and diacritic-fold Polish text for stable term matching."""
    lowered = text.casefold().replace("ł", "l")
    decomposed = unicodedata.normalize("NFKD", lowered)
    return _collapse("".join(char for char in decomposed if not unicodedata.combining(char)))
