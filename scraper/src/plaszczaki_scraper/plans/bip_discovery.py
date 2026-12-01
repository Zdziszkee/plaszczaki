"""Discover official BIP/planning pages for gminas without a plan service.

``config/plans.json`` registers 976 plan sources, but the coverage probe found
241 POG entries with no WMS/WFS/ATOM endpoint. Most of those gminas still
publish the plan-ogólny project on their official BIP, so this module builds a
*verified* fallback registry for them.

Two official discovery channels are implemented:

``malopolska``
    The Regionalny System Biuletynów Informacji Publicznej (``bip.malopolska.pl``)
    hosts most Małopolskie gminas and exposes a JSON API behind its Angular SPA.
    The module resolves a gmina to its BIP unit, walks the "Planowanie
    przestrzenne" menu and reads article titles without rendering JavaScript.

``akcessnet``
    Akcess-Net publishes a public client list for its 4BIP platform. The list
    maps a gmina to its official BIP host, and the BIP search
    (``index.php?search=...``) is server-rendered, so plan pages can be found
    and verified with plain HTTP.

Only pages that pass :func:`verify_page_text` (a planning term **and** a
plan-ogólny phrase) are accepted, and aggregators such as ``mpzp24.pl`` or
``OnGeo.pl`` are always rejected. A verified entry is appended to
``config/plan_bip_sources.json`` with its 6-digit gmina TERYT, provider,
``render`` flag and a verification note. Nothing here infers ``buildable_pct``,
zone symbols or plan boundaries.

Usage::

    python -m plaszczaki_scraper.plans.bip_discovery \
        --voivodeship malopolskie --limit 20 --dry-run --out /tmp/report.json
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_module
import json
import logging
import re
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from urllib.parse import quote_plus, urljoin, urlsplit, urlunsplit

import httpx
from lxml import html as lxml_html

from plaszczaki_scraper.config import ConfigError, load_json_config, repo_root
from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.plans.bip import BIP_SOURCES_RELATIVE_PATH, parse_bip_sources
from plaszczaki_scraper.ratelimit import HostRateLimiter

logger = logging.getLogger(__name__)

MALOPOLSKA_API = "https://bip.malopolska.pl/api"
MALOPOLSKA_BASE = "https://bip.malopolska.pl"
AKCESSNET_CLIENT_LIST = "https://www.akcessnet.eu/oferta/strony-bip/lista-klientow"

DEFAULT_TIMEOUT = 30.0
DEFAULT_RPS = 1.0
DEFAULT_MAX_ARTICLES = 500
DEFAULT_MAX_CANDIDATES = 12

PLANS_RELATIVE_PATH = Path("config") / "plans.json"
PROBE_RELATIVE_PATH = Path("data") / "cache" / "plans-probe.json"

PlanKind = Literal["mpzp", "pog", "both"]

#: Hosts that resell or aggregate planning data; never a source of truth.
AGGREGATOR_HOSTS: tuple[str, ...] = (
    "mpzp24.pl",
    "ongeo.pl",
    "e-mapa.net",
    "geoportal360.pl",
    "mapy.pl",
)

_POG_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bplan\w* ogoln\w*",
        r"\bplanu ogolnego\b",
        r"\bplan ogolny gminy\b",
        r"\bpog\b",
    )
)
_MPZP_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bmpzp\b",
        r"\bmiejscow\w* plan\w*",
        r"\bplan\w* miejscow\w*",
    )
)
_PLANNING_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bplanowanie przestrzenne\b",
        r"\bzagospodarowanie przestrzenne\b",
        r"\bplan\w* ogoln\w*",
        r"\bmpzp\b",
        r"\bmiejscow\w* plan\w*",
        r"\bakt\w* planowania przestrzennego\b",
    )
)

#: Menu labels that lead to planning content on a municipal BIP.
_PLANNING_MENU_KEYS: tuple[str, ...] = (
    "planowanie przestrzenne",
    "zagospodarowanie przestrzenne",
    "plany miejscowe",
    "plan ogolny",
    "plany zagospodarowania",
    "akty planowania",
)

_BAD_UNIT_KEYS: tuple[str, ...] = (
    "wodociag",
    "szkola",
    "muzeum",
    "szpital",
    "biblioteka",
    "osrodek",
    "centrum",
    "zwiazek",
    "powiatowy",
    "zaklad",
    "przedszkole",
    "gospodarki komunalnej",
)

_AREA_NAME_STOPWORDS = frozenset(
    {
        "urzad",
        "gminy",
        "miasta",
        "miejski",
        "miejskiego",
        "gmina",
        "miasto",
        "i",
        "w",
        "we",
        "z",
        "s",
    }
)

_TERYT_RE = re.compile(r"^\d{6}$")
_ARTICLE_LINK_RE = re.compile(r",(?P<kind>[am]),(?P<id>\d+),")


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DiscoveryTarget:
    """A gmina from ``plans.json`` that the probe found without a service."""

    teryt: str
    gmina: str
    voivodeship: str = ""
    organ: str = ""
    kind: PlanKind = "pog"

    def __post_init__(self) -> None:
        if not _TERYT_RE.match(self.teryt):
            raise ValueError(f"teryt must be a 6-digit gmina TERYT: {self.teryt!r}")
        if not self.gmina.strip():
            raise ValueError("gmina must not be empty")


@dataclass(frozen=True, slots=True)
class PlatformUnit:
    """One BIP unit/page in a platform index."""

    name: str
    url: str
    identifier: str = ""
    voivodeship: str = ""


@dataclass(frozen=True, slots=True)
class Candidate:
    """A page proposed by a platform, before content verification."""

    url: str
    platform: str
    title: str = ""
    render: bool = False


@dataclass(frozen=True, slots=True)
class Verification:
    """The verified plan family and the evidence that proved it."""

    kind: PlanKind
    evidence: str


@dataclass(frozen=True, slots=True)
class VerifiedSource:
    """A verified page ready to be appended to the BIP registry."""

    target: DiscoveryTarget
    url: str
    kind: PlanKind
    provider: Literal["bip", "geoportal"]
    render: bool
    platform: str
    title: str = ""
    evidence: str = ""

    def to_entry(self, *, verified_on: str) -> dict[str, Any]:
        """Return the JSON object ``plan_bip_sources.json`` expects."""
        note = f"Discovered by bip_discovery ({self.platform}) on {verified_on}."
        if self.title:
            note += f" Page title: {_shorten(self.title, 160)}."
        if self.evidence:
            note += f" Verification: {_shorten(self.evidence, 200)}."
        return {
            "teryt": self.target.teryt,
            "gmina": self.target.gmina,
            "kind": self.kind,
            "url": self.url,
            "provider": self.provider,
            "render": self.render,
            "notes": note,
        }


@dataclass(slots=True)
class DiscoverySummary:
    """Counters for one discovery run."""

    targets: int = 0
    discovered: int = 0
    verified: int = 0
    added: int = 0
    duplicates: int = 0
    failed: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)

    def record_failure(self, target: DiscoveryTarget, reason: str) -> None:
        self.failed += 1
        self.failures.append(
            {"teryt": target.teryt, "gmina": target.gmina, "reason": _shorten(reason, 240)}
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "targets": self.targets,
            "discovered": self.discovered,
            "verified": self.verified,
            "added": self.added,
            "duplicates": self.duplicates,
            "failed": self.failed,
            "failures": self.failures,
            "sources": self.sources,
        }

    def summary_line(self) -> str:
        return (
            f"targets={self.targets} discovered={self.discovered} "
            f"verified={self.verified} added={self.added} "
            f"duplicates={self.duplicates} failed={self.failed}"
        )


class DiscoveryPlatform(Protocol):
    """The small surface a platform index must expose to the runner."""

    name: str

    def candidates_for(self, target: DiscoveryTarget) -> list[Candidate]:
        """Return candidate official pages for ``target`` (possibly empty)."""

    def verify(self, candidate: Candidate, target: DiscoveryTarget) -> Verification | None:
        """Return a verification when ``candidate`` really is a plan page."""


# ---------------------------------------------------------------------------
# Pure helpers (offline-testable)
# ---------------------------------------------------------------------------


def fold_text(text: str) -> str:
    """Fold diacritics, unescape HTML entities and normalise whitespace."""
    unescaped = html_module.unescape(text)
    decomposed = unicodedata.normalize("NFKD", unescaped)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", stripped.casefold()).strip()


def _shorten(text: str, limit: int) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def _name_tokens(text: str) -> tuple[str, ...]:
    return tuple(token for token in fold_text(text).split() if token not in _AREA_NAME_STOPWORDS)


def _has_pog(text: str) -> bool:
    return any(pattern.search(text) for pattern in _POG_PATTERNS)


def _has_mpzp(text: str) -> bool:
    return any(pattern.search(text) for pattern in _MPZP_PATTERNS)


def _has_planning(text: str) -> bool:
    return any(pattern.search(text) for pattern in _PLANNING_PATTERNS)


def is_pog_title(text: str) -> bool:
    """Return true when a title/menu label names the plan ogólny."""
    return _has_pog(fold_text(text))


def classify_kind(text: str) -> PlanKind | None:
    """Classify planning text as mpzp, pog, both or unknown.

    A page that mentions both families is ``"both"``; a page that only names
    MPZP is not a POG candidate.
    """
    folded = fold_text(text)
    has_pog = _has_pog(folded)
    has_mpzp = _has_mpzp(folded)
    if has_pog and has_mpzp:
        return "both"
    if has_pog:
        return "pog"
    if has_mpzp:
        return "mpzp"
    return None


def verify_page_text(text: str) -> Verification | None:
    """Accept a page only when it names planning **and** the plan ogólny.

    This is deliberately stricter than :func:`classify_kind`: a generic
    "planowanie przestrzenne" page does not pass, and an MPZP-only page does
    not pass. The returned evidence is the sentence fragment around the first
    POG match, so registry notes explain why the URL was accepted.
    """
    folded = fold_text(text)
    if len(folded) < 20 or not _has_planning(folded) or not _has_pog(folded):
        return None
    kind = classify_kind(folded)
    if kind == "mpzp":
        return None
    match: re.Match[str] | None = None
    for pattern in _POG_PATTERNS:
        match = pattern.search(folded)
        if match is not None:
            break
    if match is None:  # pragma: no cover - guarded by _has_pog above
        return None
    start = max(0, match.start() - 60)
    end = min(len(folded), match.end() + 80)
    return Verification(kind=kind or "pog", evidence=folded[start:end].strip())


def is_official_url(url: str) -> bool:
    """Reject aggregators and non-http(s) URLs; accept official pages."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return False
    host = parts.netloc.casefold().removeprefix("www.")
    return not any(host == bad or host.endswith(f".{bad}") for bad in AGGREGATOR_HOSTS)


def normalize_source_url(url: str) -> str:
    """Normalise a URL for duplicate detection (scheme/host case, trailing slash)."""
    parts = urlsplit(url.strip())
    host = parts.netloc.casefold().removeprefix("www.")
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.casefold(), host, path, parts.query, ""))


def _url_has_article_id(url: str) -> tuple[str, str] | None:
    match = _ARTICLE_LINK_RE.search(url)
    if match is None:
        return None
    return match.group("kind"), match.group("id")


# ---------------------------------------------------------------------------
# Target loading
# ---------------------------------------------------------------------------


def load_targets(
    plans_payload: dict[str, Any],
    probe_payload: dict[str, Any],
    *,
    kind: PlanKind = "pog",
    voivodeship: str | None = None,
    limit: int | None = None,
) -> list[DiscoveryTarget]:
    """Join ``plans.json`` and the probe report into no-service targets."""
    if kind not in {"mpzp", "pog", "both"}:
        raise ValueError(f"unsupported plan kind: {kind!r}")
    if limit is not None and limit < 0:
        raise ValueError("limit must not be negative")

    sources = plans_payload.get("sources")
    if not isinstance(sources, list):
        raise ConfigError("plans payload must contain a 'sources' array")
    results = probe_payload.get("results")
    if not isinstance(results, list):
        raise ConfigError("probe payload must contain a 'results' array")

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in sources:
        if not isinstance(raw, dict):
            continue
        teryt = raw.get("teryt_gmina")
        source_kind = raw.get("kind")
        if isinstance(teryt, str) and isinstance(source_kind, str):
            by_key[(teryt, source_kind)] = raw

    wanted = voivodeship.casefold() if voivodeship else None
    targets: list[DiscoveryTarget] = []
    seen: set[tuple[str, str]] = set()
    for raw in results:
        if not isinstance(raw, dict):
            continue
        if raw.get("status") != "no_service":
            continue
        source_kind = raw.get("kind")
        if kind != "both" and source_kind != kind:
            continue
        teryt = raw.get("teryt_gmina")
        gmina = raw.get("gmina")
        if not isinstance(teryt, str) or not isinstance(gmina, str):
            continue
        if not _TERYT_RE.match(teryt):
            continue
        source = by_key.get((teryt, str(source_kind)), {})
        target_voivodeship = str(source.get("voivodeship") or "")
        if wanted is not None and target_voivodeship.casefold() != wanted:
            continue
        key = (teryt, gmina)
        if key in seen:
            continue
        seen.add(key)
        targets.append(
            DiscoveryTarget(
                teryt=teryt,
                gmina=gmina,
                voivodeship=target_voivodeship,
                organ=str(source.get("organ") or ""),
                kind=cast(PlanKind, source_kind),
            )
        )
        if limit is not None and len(targets) >= limit:
            break
    return targets


# ---------------------------------------------------------------------------
# Platform parsing
# ---------------------------------------------------------------------------


def parse_malopolska_units(payload: Any) -> list[PlatformUnit]:
    """Parse ``/api/units/search`` responses into platform units."""
    if not isinstance(payload, list):
        raise ValueError("Malopolska units payload must be a list")
    units: list[PlatformUnit] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        friendly = raw.get("friendlyUrl")
        name = raw.get("fullName") or raw.get("shortName")
        if not isinstance(friendly, str) or not friendly.strip():
            continue
        if not isinstance(name, str) or not name.strip():
            continue
        units.append(
            PlatformUnit(
                name=name.strip(),
                url=f"{MALOPOLSKA_BASE}/{friendly.strip()}",
                identifier=friendly.strip(),
            )
        )
    return units


def select_malopolska_unit(
    units: Sequence[PlatformUnit],
    gmina: str,
    organ: str = "",
) -> PlatformUnit | None:
    """Pick the municipal BIP unit whose name best matches ``gmina``.

    Matching is token based, so "Brzesko" does not select "Nowe Brzesko".
    The organ (wójt/burmistrz/prezydent) disambiguates rural and urban gminas
    that share a name, and non-municipal units (schools, water utilities,
    libraries) are penalised.
    """
    wanted = _name_tokens(gmina)
    if not wanted:
        return None
    wanted_text = " ".join(wanted)
    organ_text = fold_text(organ)
    scored: list[tuple[int, PlatformUnit]] = []
    for unit in units:
        name = fold_text(unit.name)
        tokens = name.split()
        if not _contains_token_sequence(tokens, wanted):
            continue
        score = 10
        if name.startswith("urzad"):
            score += 4
        if "gmin" in name or "miast" in name:
            score += 2
        if name in {
            f"urzad gminy {wanted_text}",
            f"urzad miasta {wanted_text}",
            f"urzad miejski {wanted_text}",
            f"gmina {wanted_text}",
        }:
            score += 6
        # A different locality prefixed to the name (Nowe Brzesko vs Brzesko).
        score -= _extra_area_tokens(tokens, wanted) * 4
        if any(bad in name for bad in _BAD_UNIT_KEYS):
            score -= 25
        if "wojt" in organ_text:
            if "miasta" in name and "miasta i gminy" not in name:
                score -= 6
            if "gminy" in name:
                score += 2
        elif "burmistrz" in organ_text:
            if "miasta" in name or "miejski" in name:
                score += 3
            if name.startswith("urzad gminy"):
                score -= 4
        elif "prezydent" in organ_text and "miasta" in name:
            score += 3
        scored.append((score, unit))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1].name))
    best_score, best = scored[0]
    if best_score <= 0:
        return None
    return best


def _token_matches(word: str, wanted: str) -> bool:
    """Match a Polish inflected token against the nominative gmina token.

    "Brzesko" must match "w Brzesku", "Lipnica Murowana" must match "Lipnicy
    Murowanej", but "Nowe" must not match "Nowy". The common-prefix rule keeps
    short function words out and is deliberately conservative.
    """
    if word == wanted:
        return True
    shorter = min(len(word), len(wanted))
    if shorter < 5:
        return False
    common = 0
    for left, right in zip(word, wanted, strict=False):
        if left != right:
            break
        common += 1
    if shorter == 5:
        return common >= 4
    return common >= shorter - 1


def _contains_token_sequence(tokens: Sequence[str], wanted: Sequence[str]) -> bool:
    size = len(wanted)
    for index in range(len(tokens) - size + 1):
        if all(_token_matches(tokens[index + offset], wanted[offset]) for offset in range(size)):
            return True
    return False


def _extra_area_tokens(tokens: Sequence[str], wanted: Sequence[str]) -> int:
    """Count locality tokens immediately before the matched gmina name.

    "urzad gminy i miasta nowe brzesko" for gmina "Brzesko" adds one extra
    area token ("nowe"), while "urzad miejski w brzesku" adds none.
    """
    size = len(wanted)
    for index in range(len(tokens) - size + 1):
        if all(_token_matches(tokens[index + offset], wanted[offset]) for offset in range(size)):
            prefix = [token for token in tokens[:index] if token not in _AREA_NAME_STOPWORDS]
            return len(prefix)
    return 0


def planning_menu_nodes(menu_payload: Any) -> list[dict[str, Any]]:
    """Return top-level menu nodes that look like planning sections."""
    if not isinstance(menu_payload, list):
        return []
    nodes: list[dict[str, Any]] = []
    for raw in menu_payload:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        link = raw.get("link")
        node_id = raw.get("id")
        if not isinstance(name, str):
            continue
        folded = fold_text(name)
        if not any(key in folded for key in _PLANNING_MENU_KEYS):
            continue
        if not isinstance(link, str) or not link.strip():
            continue
        if node_id is None:
            continue
        nodes.append({"id": str(node_id), "name": name.strip(), "link": link.strip()})
    return nodes


def extract_article_entries(payload: Any) -> list[dict[str, str]]:
    """Extract ``(id, link, title)`` triples from a menu article listing.

    The API stores titles in ``aliasFields``/``columnFields``; the plain
    ``title`` key is usually null in list responses.
    """
    if not isinstance(payload, dict):
        return []
    raw_articles = payload.get("articles")
    if not isinstance(raw_articles, list):
        return []
    entries: list[dict[str, str]] = []
    for raw in raw_articles:
        if not isinstance(raw, dict):
            continue
        link = raw.get("link")
        article_id = raw.get("id")
        if not isinstance(link, str) or not link.strip() or article_id is None:
            continue
        title = _article_title(raw)
        entries.append({"id": str(article_id), "link": link.strip(), "title": title})
    return entries


def _strip_fragment(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _article_title(raw: dict[str, Any]) -> str:
    """Read the article title, preferring a field explicitly tagged ``title``."""
    for key in ("aliasFields", "columnFields"):
        fields = raw.get(key)
        if not isinstance(fields, list):
            continue
        tagged: list[str] = []
        values: list[str] = []
        for item in fields:
            if not isinstance(item, dict) or not isinstance(item.get("value"), str):
                continue
            value = cast(str, item["value"])
            values.append(value)
            label = item.get("alias") or item.get("fieldId")
            if label == "title":
                tagged.append(value)
        joined = " ".join(tagged or values)
        if fold_text(joined):
            return html_module.unescape(re.sub(r"<[^>]+>", " ", joined)).strip()
    title = raw.get("title")
    return title.strip() if isinstance(title, str) else ""


def parse_akcessnet_clients(html: str) -> list[PlatformUnit]:
    """Parse Akcess-Net's public 4BIP client list.

    Each row has a municipal office name in ``<th>``, a link to the BIP host
    and the voivodeship in the first ``<td>``. Non-municipal clients are kept
    but the resolver only selects rows that name the requested gmina.
    """
    document = lxml_html.fromstring(html)
    units: list[PlatformUnit] = []
    for row in document.xpath("//tr"):
        cells = row.xpath("./td")
        header = row.xpath("./th")
        if len(cells) < 2 or not header:
            continue
        anchors = row.xpath(".//a[@href]")
        if not anchors:
            continue
        href = anchors[0].get("href")
        if not href:
            continue
        name = _collapse_text(header[0])
        voivodeship = _collapse_text(cells[0])
        if not name or not voivodeship:
            continue
        units.append(
            PlatformUnit(
                name=name,
                url=urljoin("https://www.akcessnet.eu/", href.strip()),
                voivodeship=voivodeship,
            )
        )
    return units


def select_platform_unit(
    units: Sequence[PlatformUnit],
    target: DiscoveryTarget,
) -> PlatformUnit | None:
    """Select a client-list row for a gmina, honouring the voivodeship."""
    wanted = _name_tokens(target.gmina)
    if not wanted:
        return None
    organ_text = fold_text(target.organ)
    target_voivodeship = fold_text(target.voivodeship)
    scored: list[tuple[int, PlatformUnit]] = []
    for unit in units:
        if (
            target_voivodeship
            and fold_text(unit.voivodeship)
            and (target_voivodeship not in fold_text(unit.voivodeship))
        ):
            continue
        name = fold_text(unit.name)
        tokens = name.split()
        if not _contains_token_sequence(tokens, wanted):
            continue
        if not name.startswith(("urzad", "gmina", "miasto")):
            continue
        if any(bad in name for bad in _BAD_UNIT_KEYS):
            continue
        score = 10
        score -= _extra_area_tokens(tokens, wanted) * 4
        if name in {
            f"urzad gminy {target.gmina}".casefold(),
            f"urzad miasta {target.gmina}".casefold(),
        }:
            score += 5
        if "wojt" in organ_text and "gminy" in name:
            score += 2
        if "burmistrz" in organ_text and ("miasta" in name or "miejski" in name):
            score += 2
        if "prezydent" in organ_text and "miasta" in name:
            score += 2
        scored.append((score, unit))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1].url))
    return scored[0][1]


def parse_search_links(html: str, base_url: str) -> list[Candidate]:
    """Extract plan-looking links from a server-rendered BIP search page."""
    document = lxml_html.fromstring(html)
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for anchor in document.xpath("//a[@href]"):
        href = anchor.get("href")
        if not href:
            continue
        href = href.strip()
        if href.startswith(("#", "javascript:", "mailto:")):
            continue
        text = _collapse_text(anchor)
        if not text:
            continue
        folded = fold_text(text)
        if "plan ogolny" not in folded and not is_pog_title(text):
            continue
        url = _strip_fragment(urljoin(base_url, href))
        if "search=" in url or not is_official_url(url):
            continue
        key = normalize_source_url(url)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(Candidate(url=url, platform="akcessnet-4bip", title=text, render=False))
    return candidates


def _collapse_text(element: Any) -> str:
    return re.sub(r"\s+", " ", element.text_content()).strip()


# ---------------------------------------------------------------------------
# Registry merging and writing
# ---------------------------------------------------------------------------


def merge_sources(
    existing: Sequence[dict[str, Any]],
    new_entries: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Append entries that are not already present, preserving page order.

    Duplicates are detected by ``(teryt, normalized URL)``. Existing entries
    are never replaced, so a hand-curated note/flag wins over discovery.
    """
    merged = [dict(entry) for entry in existing]
    seen: set[tuple[str, str]] = set()
    for entry in merged:
        teryt = entry.get("teryt")
        url = entry.get("url")
        if isinstance(teryt, str) and isinstance(url, str):
            seen.add((teryt, normalize_source_url(url)))
    added = 0
    for entry in new_entries:
        teryt = entry.get("teryt")
        url = entry.get("url")
        if not isinstance(teryt, str) or not isinstance(url, str):
            continue
        key = (teryt, normalize_source_url(url))
        if key in seen:
            continue
        seen.add(key)
        merged.append(dict(entry))
        added += 1
    return merged, added


def build_registry_payload(
    existing: dict[str, Any],
    new_entries: Sequence[dict[str, Any]],
) -> tuple[dict[str, Any], int]:
    """Return a validated registry payload plus the number of appended rows."""
    raw_sources = existing.get("sources")
    if not isinstance(raw_sources, list):
        raw_sources = []
    merged, added = merge_sources(raw_sources, new_entries)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "notes": existing.get("notes", []),
        "sources": merged,
    }
    if merged:
        parse_bip_sources(payload)
    return payload, added


def write_registry(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write the BIP registry as UTF-8 JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def load_registry(path: Path) -> dict[str, Any]:
    """Load an existing registry or return an empty valid shell."""
    if not path.is_file():
        return {"schema_version": 1, "notes": [], "sources": []}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ConfigError(f"BIP registry must be a JSON object: {path}")
    return payload


# ---------------------------------------------------------------------------
# HTTP cache and fetch helper
# ---------------------------------------------------------------------------


class DiscoveryCache:
    """A tiny JSON/text cache shared by the platform clients."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = Path(directory) if directory is not None else None
        self._memory: dict[str, str] = {}

    def _path(self, key: str, suffix: str) -> Path | None:
        if self.directory is None:
            return None
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.directory / f"{digest}{suffix}"

    def get(self, key: str) -> str | None:
        if key in self._memory:
            return self._memory[key]
        path = self._path(key, ".txt")
        if path is None or not path.is_file():
            return None
        try:
            value = path.read_text(encoding="utf-8")
        except OSError:
            return None
        self._memory[key] = value
        return value

    def get_json(self, key: str) -> Any | None:
        raw = self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def put(self, key: str, value: str) -> None:
        self._memory[key] = value
        path = self._path(key, ".txt")
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(value, encoding="utf-8")
            temporary.replace(path)
        except OSError:
            pass

    def put_json(self, key: str, value: Any) -> None:
        self.put(key, json.dumps(value, ensure_ascii=False))


class Fetcher:
    """Rate-limited, cached GETs used by both platform clients."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        cache: DiscoveryCache | None = None,
        limiter: HostRateLimiter | None = None,
        rps: float = DEFAULT_RPS,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.client = client
        self.cache = cache or DiscoveryCache()
        self.limiter = limiter or HostRateLimiter(rps)
        self.rps = rps
        self.timeout = timeout

    def get_text(self, url: str, *, headers: dict[str, str] | None = None) -> str:
        cached = self.cache.get(url)
        if cached is not None:
            return cached
        self.limiter.wait(url, self.rps)
        request_headers = {"User-Agent": user_agent()}
        if headers:
            request_headers.update(headers)
        response = self.client.get(
            url,
            headers=request_headers,
            timeout=self.timeout,
            follow_redirects=True,
        )
        response.raise_for_status()
        text = response.text
        self.cache.put(url, text)
        return text

    def get_json(self, url: str) -> Any:
        cached = self.cache.get_json(url)
        if cached is not None:
            return cached
        raw = self.get_text(url, headers={"Accept": "application/json"})
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"expected JSON from {url}") from exc
        self.cache.put_json(url, payload)
        return payload


# ---------------------------------------------------------------------------
# Małopolska regional BIP platform
# ---------------------------------------------------------------------------


class MalopolskaPlatform:
    """Resolve gminas through the bip.malopolska.pl JSON API.

    The public site is an Angular SPA, so plain HTML has no links. The API
    behind it exposes units, menus and article JSON, which this class uses to
    find POG pages without launching a browser. Verified entries keep the
    human-facing URL and are marked ``render: true`` because the adapter's
    plain HTML fetch still sees only the SPA shell.
    """

    name = "malopolska-bip"
    unit_phrases = ("urz", "gmin", "miast")
    render = True

    def __init__(
        self,
        fetcher: Fetcher,
        *,
        api_base: str = MALOPOLSKA_API,
        base_url: str = MALOPOLSKA_BASE,
        max_articles: int = DEFAULT_MAX_ARTICLES,
        max_candidates: int = DEFAULT_MAX_CANDIDATES,
    ) -> None:
        self.fetcher = fetcher
        self.api_base = api_base.rstrip("/")
        self.base_url = base_url.rstrip("/")
        self.max_articles = max_articles
        self.max_candidates = max_candidates
        self._units: list[PlatformUnit] | None = None

    def units(self) -> list[PlatformUnit]:
        if self._units is not None:
            return self._units
        merged: dict[str, PlatformUnit] = {}
        for phrase in self.unit_phrases:
            url = f"{self.api_base}/units/search?phrase={quote_plus(phrase)}"
            try:
                payload = self.fetcher.get_json(url)
            except (httpx.HTTPError, ValueError) as exc:
                logger.debug("Malopolska unit search failed for %r: %s", phrase, exc)
                continue
            for unit in parse_malopolska_units(payload):
                merged.setdefault(unit.identifier, unit)
        self._units = list(merged.values())
        return self._units

    def resolve(self, target: DiscoveryTarget) -> PlatformUnit | None:
        if target.voivodeship and "malopolskie" not in fold_text(target.voivodeship):
            return None
        return select_malopolska_unit(self.units(), target.gmina, target.organ)

    def candidates_for(self, target: DiscoveryTarget) -> list[Candidate]:
        unit = self.resolve(target)
        if unit is None:
            return []
        context = self._get_json(f"/contexts/{unit.identifier}")
        if not isinstance(context, dict):
            return []
        menu_id = context.get("defaultMenuId")
        if not isinstance(menu_id, (str, int)):
            return []
        menu = self._get_json(f"/menu/{menu_id}")
        nodes = planning_menu_nodes(menu)
        candidates: list[Candidate] = []
        seen: set[str] = set()

        def add(url: str, title: str) -> None:
            if not is_official_url(url) or url.casefold().endswith(".pdf"):
                return
            key = normalize_source_url(url)
            if key in seen:
                return
            seen.add(key)
            candidates.append(
                Candidate(url=url, platform=self.name, title=title, render=self.render)
            )

        for node in nodes:
            node_url = f"{self.base_url}/{node['link']}"
            if is_pog_title(node["name"]):
                add(node_url, node["name"])
            for entry in self._menu_articles(node["id"]):
                if is_pog_title(entry["title"]):
                    add(f"{self.base_url}/{entry['link']}", entry["title"])
            if len(candidates) >= self.max_candidates:
                break
        return candidates[: self.max_candidates]

    def _menu_articles(self, menu_id: str) -> list[dict[str, str]]:
        entries: list[dict[str, str]] = []
        offset = 0
        while offset < self.max_articles:
            payload = self._get_json(
                f"/menu/{menu_id}/articles?limit=100&offset={offset}",
            )
            if not isinstance(payload, dict):
                break
            entries.extend(extract_article_entries(payload))
            total = payload.get("total")
            offset += 100
            if not isinstance(total, int) or offset >= min(total, self.max_articles):
                break
        return entries

    def verify(self, candidate: Candidate, target: DiscoveryTarget) -> Verification | None:
        parsed = _url_has_article_id(candidate.url)
        if parsed is not None:
            link_kind, article_id = parsed
            if link_kind == "a":
                payload = self._get_json(f"/articles/{article_id}")
                if isinstance(payload, dict):
                    text = _malopolska_article_text(payload)
                    result = verify_page_text(text)
                    if result is not None:
                        return result
            elif link_kind == "m":
                payload = self._get_json(f"/menu/{article_id}/articles?limit=100&offset=0")
                if isinstance(payload, dict):
                    text = _malopolska_menu_text(payload)
                    result = verify_page_text(text)
                    if result is not None:
                        return result
        # A POG-labelled menu node is itself the official section page.
        if is_pog_title(candidate.title):
            return Verification(kind="pog", evidence=f"menu label: {candidate.title}")
        return None

    def _get_json(self, path: str) -> Any | None:
        try:
            return self.fetcher.get_json(f"{self.api_base}{path}")
        except (httpx.HTTPError, ValueError) as exc:
            logger.debug("Malopolska API request failed for %s: %s", path, exc)
            return None


def _malopolska_article_text(payload: dict[str, Any]) -> str:
    parts = [str(payload.get("title") or "")]
    for field_name in ("aliasFields", "menuPath"):
        fields = payload.get(field_name)
        if isinstance(fields, list):
            for item in fields:
                if isinstance(item, dict):
                    value = item.get("value") or item.get("name")
                    if isinstance(value, str):
                        parts.append(value)
    content = payload.get("content")
    if isinstance(content, str):
        parts.append(re.sub(r"<[^>]+>", " ", html_module.unescape(content)))
    return " ".join(parts)


def _malopolska_menu_text(payload: dict[str, Any]) -> str:
    parts = [str(payload.get("listTitle") or "")]
    menu_path = payload.get("menuPath")
    if isinstance(menu_path, list):
        for item in menu_path:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                parts.append(item["name"])
    for entry in extract_article_entries(payload):
        parts.append(entry["title"])
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Akcess-Net 4BIP platform
# ---------------------------------------------------------------------------


class AkcessNetPlatform:
    """Resolve gminas through the public 4BIP client list and BIP search."""

    name = "akcessnet-4bip"
    render = False

    def __init__(
        self,
        fetcher: Fetcher,
        *,
        client_list_url: str = AKCESSNET_CLIENT_LIST,
        max_candidates: int = 5,
    ) -> None:
        self.fetcher = fetcher
        self.client_list_url = client_list_url
        self.max_candidates = max_candidates
        self._units: list[PlatformUnit] | None = None

    def units(self) -> list[PlatformUnit]:
        if self._units is not None:
            return self._units
        try:
            html = self.fetcher.get_text(self.client_list_url)
        except httpx.HTTPError as exc:
            logger.debug("Akcess-Net client list failed: %s", exc)
            self._units = []
            return self._units
        self._units = parse_akcessnet_clients(html)
        return self._units

    def resolve(self, target: DiscoveryTarget) -> PlatformUnit | None:
        return select_platform_unit(self.units(), target)

    def candidates_for(self, target: DiscoveryTarget) -> list[Candidate]:
        unit = self.resolve(target)
        if unit is None:
            return []
        search_url = f"{unit.url.rstrip('/')}/index.php?search={quote_plus('plan ogólny')}"
        try:
            html = self.fetcher.get_text(search_url)
        except httpx.HTTPError as exc:
            logger.debug("Akcess-Net search failed for %s: %s", unit.url, exc)
            return []
        return parse_search_links(html, search_url)[: self.max_candidates]

    def verify(self, candidate: Candidate, target: DiscoveryTarget) -> Verification | None:
        try:
            html = self.fetcher.get_text(candidate.url)
        except httpx.HTTPError as exc:
            logger.debug("Akcess-Net page failed for %s: %s", candidate.url, exc)
            return None
        return verify_page_text(_visible_text(html))


def _visible_text(html: str) -> str:
    document = lxml_html.fromstring(html)
    for node in document.xpath("//script|//style|//noscript"):
        node.getparent().remove(node)
    return _collapse_text(document)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run_discovery(
    targets: Sequence[DiscoveryTarget],
    platforms: Sequence[DiscoveryPlatform],
    *,
    registry_path: Path,
    dry_run: bool = True,
    today: str | None = None,
) -> DiscoverySummary:
    """Resolve, verify and (unless ``dry_run``) append registry entries."""
    summary = DiscoverySummary(targets=len(targets))
    verified_sources: list[VerifiedSource] = []
    verified_on = today or date.today().isoformat()

    for target in targets:
        found = 0
        accepted = False
        reasons: list[str] = []
        for platform in platforms:
            try:
                candidates = platform.candidates_for(target)
            except Exception as exc:  # pragma: no cover - defensive platform boundary
                reasons.append(f"{platform.name}: {type(exc).__name__}: {exc}")
                continue
            summary.discovered += len(candidates)
            found += len(candidates)
            for candidate in candidates:
                try:
                    verification = platform.verify(candidate, target)
                except Exception as exc:  # pragma: no cover - defensive platform boundary
                    reasons.append(f"{platform.name}: verify {type(exc).__name__}: {exc}")
                    continue
                if verification is None or verification.kind == "mpzp":
                    continue
                verified_sources.append(
                    VerifiedSource(
                        target=target,
                        url=candidate.url,
                        kind=verification.kind,
                        provider="bip",
                        render=candidate.render,
                        platform=platform.name,
                        title=candidate.title,
                        evidence=verification.evidence,
                    )
                )
                accepted = True
                break
            if accepted:
                break
        if not accepted:
            if found == 0:
                reason = "; ".join(reasons) if reasons else "no candidate page found"
            else:
                reason = f"{found} candidate page(s) did not pass verification"
                if reasons:
                    reason += "; " + "; ".join(reasons)
            summary.record_failure(target, reason)

    entries = [source.to_entry(verified_on=verified_on) for source in verified_sources]
    summary.verified = len(entries)
    summary.sources = entries
    payload, added = build_registry_payload(load_registry(registry_path), entries)
    summary.added = added
    summary.duplicates = len(entries) - added
    if not dry_run and added:
        write_registry(registry_path, payload)
    return summary


def default_registry_path() -> Path:
    """Return the curated BIP registry path in the checkout or config dir."""
    return _config_path(BIP_SOURCES_RELATIVE_PATH)


def _config_path(relative: Path) -> Path:
    try:
        from plaszczaki_scraper.config import find_config_path

        return find_config_path(relative)
    except ConfigError:
        return repo_root() / "scraper" / relative


def load_discovery_targets(
    *,
    plans_path: Path | None = None,
    probe_path: Path | None = None,
    kind: PlanKind = "pog",
    voivodeship: str | None = None,
    limit: int | None = None,
) -> list[DiscoveryTarget]:
    """Load targets from the repository config and probe cache."""
    plans_payload = _load_json(plans_path, PLANS_RELATIVE_PATH)
    probe_payload = _load_json(probe_path, PROBE_RELATIVE_PATH)
    return load_targets(
        plans_payload,
        probe_payload,
        kind=kind,
        voivodeship=voivodeship,
        limit=limit,
    )


def _load_json(path: Path | None, relative: Path) -> dict[str, Any]:
    if path is None:
        if relative.parts[0] == "data":
            path = repo_root() / "scraper" / relative
        else:
            return load_json_config(relative)
    resolved = Path(path).expanduser().resolve()
    payload = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ConfigError(f"JSON object expected: {resolved}")
    return payload


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Discover and verify official BIP planning pages for plan sources without services.",
    )
    parser.add_argument("--limit", type=int, default=None, help="maximum number of gminas")
    parser.add_argument("--teryt", default=None, help="comma-separated 6-digit TERYT filter")
    parser.add_argument(
        "--voivodeship", default=None, help="only this voivodeship (e.g. malopolskie)"
    )
    parser.add_argument(
        "--platform",
        action="append",
        choices=("malopolska", "akcessnet"),
        default=None,
        help="platform index to use (repeatable; default: both)",
    )
    parser.add_argument("--plans", type=Path, default=None, help="path to plans.json")
    parser.add_argument("--probe", type=Path, default=None, help="path to plans-probe.json")
    parser.add_argument("--config", type=Path, default=None, help="path to plan_bip_sources.json")
    parser.add_argument("--cache-dir", type=Path, default=None, help="HTTP cache directory")
    parser.add_argument(
        "--rps", type=float, default=DEFAULT_RPS, help="requests per second per host"
    )
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout seconds"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="verify but do not write the registry"
    )
    parser.add_argument("--out", type=Path, default=None, help="write the JSON report here")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    return parser


def _select_targets(
    targets: Sequence[DiscoveryTarget],
    *,
    teryt: str | None,
    limit: int | None,
) -> list[DiscoveryTarget]:
    selected = list(targets)
    if teryt:
        wanted = {item.strip() for item in teryt.split(",") if item.strip()}
        selected = [target for target in selected if target.teryt in wanted]
    if limit is not None:
        selected = selected[: max(0, limit)]
    return selected


def main(argv: Sequence[str] | None = None) -> int:
    """Run the discovery CLI and return a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    registry_path = args.config or default_registry_path()
    targets = load_discovery_targets(
        plans_path=args.plans,
        probe_path=args.probe,
        kind="pog",
        voivodeship=args.voivodeship,
        limit=None,
    )
    targets = _select_targets(targets, teryt=args.teryt, limit=args.limit)

    cache_dir = args.cache_dir or (repo_root() / "data" / "cache" / "bip-discovery")
    fetcher = Fetcher(
        httpx.Client(),
        cache=DiscoveryCache(cache_dir),
        rps=args.rps,
        timeout=args.timeout,
    )
    selected_platforms = set(args.platform or ("malopolska", "akcessnet"))
    platforms: list[DiscoveryPlatform] = []
    if "malopolska" in selected_platforms:
        platforms.append(MalopolskaPlatform(fetcher))
    if "akcessnet" in selected_platforms:
        platforms.append(AkcessNetPlatform(fetcher))

    try:
        summary = run_discovery(
            targets,
            platforms,
            registry_path=registry_path,
            dry_run=bool(args.dry_run),
        )
    finally:
        fetcher.client.close()

    report = summary.to_dict()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for entry in summary.sources:
            print(f"VERIFIED {entry['teryt']} {entry['gmina']}: {entry['url']}")
        for failure in summary.failures:
            print(f"NOT FOUND {failure['teryt']} {failure['gmina']}: {failure['reason']}")
        print(summary.summary_line())
        if args.dry_run:
            print("dry run: registry not modified")
        elif summary.added:
            print(f"registry updated: {registry_path}")
        else:
            print("registry unchanged: no new verified entries")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
