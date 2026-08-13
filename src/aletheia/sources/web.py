"""
Retrieval layer: source registry, web search, page fetching, ESCO and O*NET API.

Two deliberately different paths:

  TIER A (official dictionaries) -> structured API connectors.
      ESCO exposes a public API; O*NET exposes both an API and a downloadable
      database (see `onet_db.py`). Querying those is far more reliable than
      asking a search engine to find the page and then asking an LLM to read it.
      There is no room for hallucination: the JSON comes from the authority.

  TIER B (job boards) -> domain-restricted web search + fetch.
      Useful only to VALIDATE MARKET TRENDS, never as sole ground truth.

Both paths end in the same place: `Evidence` chunks with a real URL.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

import requests
import yaml

from ..core.schemas import Evidence, Tier
from ..core.store import EvidenceStore

USER_AGENT = "AletheIA/1.0 (occupational research; contact: your-email@example.com)"
TIMEOUT = 30
CHUNK_CHARS = 2400
CHUNK_OVERLAP = 250


# =========================================================================
# Source registry
# =========================================================================
@dataclass
class Source:
    id: str
    name: str
    tier: Tier
    access: str
    domains: list[str]
    dimensions: list[str]
    api_base: str = ""
    notes: str = ""


class SourceRegistry:
    def __init__(self, path: str = "config/sources.yaml"):
        cfg = yaml.safe_load(open(path, encoding="utf-8"))
        self.thresholds: dict[str, Any] = cfg["thresholds"]
        self.sources: dict[str, Source] = {}
        for entry in cfg["sources"]:
            self.sources[entry["id"]] = Source(
                id=entry["id"], name=entry["name"], tier=Tier(entry["tier"]),
                access=entry["access"], domains=entry["domains"],
                dimensions=entry.get("dimensions", []),
                api_base=entry.get("api_base", ""), notes=entry.get("notes", ""))

    def for_dimension(self, dimension_id: str,
                      tier: Optional[Tier] = None) -> list[Source]:
        out = [s for s in self.sources.values() if dimension_id in s.dimensions]
        if tier:
            out = [s for s in out if s.tier == tier]
        return sorted(out, key=lambda s: s.tier.value)

    def by_domain(self, url: str) -> Optional[Source]:
        for source in self.sources.values():
            if any(d in url for d in source.domains):
                return source
        return None


# =========================================================================
# Chunking
# =========================================================================
def chunk_text(text: str, size: int = CHUNK_CHARS,
               overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Overlapping chunks, cut at paragraph or sentence boundaries where possible."""
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) <= size:
        return [text] if text else []
    chunks, i = [], 0
    while i < len(text):
        end = min(i + size, len(text))
        if end < len(text):
            cut = max(text.rfind("\n\n", i, end), text.rfind(". ", i, end))
            if cut > i + size // 2:
                end = cut + 1
        piece = text[i:end].strip()
        if len(piece) > 120:
            chunks.append(piece)
        # Stop once the window reaches the end. Without this the next `i`
        # (end - overlap) lands back inside the text and the loop keeps
        # emitting near-duplicate tails, one character apart, until the slice
        # falls under the length floor — ~130 junk chunks per block.
        if end >= len(text):
            break
        i = max(end - overlap, i + 1)
    return chunks


# =========================================================================
# O*NET Web Services API (fallback — see onet_db.py for the preferred path)
# =========================================================================
class ONetApiConnector:
    """
    Three authentication modes, in order of preference:
      1. API v2      -> `X-API-Key` header.          Env: ONET_API_KEY
      2. API v1.9    -> HTTP Basic.                  Env: ONET_USER / ONET_PASSWORD
      3. none        -> inactive; pipeline falls back to web search.

    Note: O*NET does not support personal use of the Web Services, and its terms
    require published output to be freely accessible without registration. For a
    personal or research project, prefer the downloadable database (`onet_db.py`).
    """

    V2_BASES = ("https://services.onetcenter.org/v2",
                "https://services.onetcenter.org/ws")
    V19_BASE = "https://services.onetcenter.org/v1.9/ws"

    ENDPOINTS: dict[str, list[str]] = {
        "academic_credentials": ["details/education", "details/job_zone"],
        "behavioral_competencies": ["details/work_styles", "details/abilities"],
        "technical_skills_knowledge": ["details/skills", "details/knowledge",
                                       "details/technology_skills"],
        "job_functions": ["details/tasks", "details/work_activities",
                          "details/detailed_work_activities"],
        "responsibilities": ["details/work_activities", "details/work_context"],
        "work_experience": ["details/job_zone", "details/education",
                            "details/apprenticeship"],
    }

    def __init__(self):
        self.api_key = os.getenv("ONET_API_KEY", "").strip()
        self.user = os.getenv("ONET_USER", "").strip()
        self.password = os.getenv("ONET_PASSWORD", "").strip()

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT,
                                     "Accept": "application/json"})
        if self.api_key:
            self.mode = "v2"
            self.session.headers["X-API-Key"] = self.api_key
            self.base = self._discover_base()
        elif self.user and self.password:
            self.mode = "v1.9"
            self.session.auth = (self.user, self.password)
            self.base = self.V19_BASE
        else:
            self.mode = "inactive"
            self.base = self.V2_BASES[0]
        self.active = self.mode != "inactive"

    def _discover_base(self) -> str:
        """404 = wrong path. 200/401/403 = right path. Keep that one."""
        for base in self.V2_BASES:
            try:
                if self.session.get(f"{base}/about", timeout=15).status_code != 404:
                    return base
            except Exception:
                continue
        return self.V2_BASES[0]

    def search_occupation(self, term: str, limit: int = 5) -> list[dict]:
        if not self.active:
            return []
        try:
            resp = self.session.get(f"{self.base}/online/search",
                                    params={"keyword": term, "end": limit},
                                    timeout=TIMEOUT)
            resp.raise_for_status()
            return resp.json().get("occupation", [])
        except Exception:
            return []

    def _detail(self, soc: str, endpoint: str) -> Optional[dict]:
        if not self.active:
            return None
        try:
            resp = self.session.get(
                f"{self.base}/online/occupations/{soc}/{endpoint}", timeout=TIMEOUT)
            return resp.json() if resp.status_code == 200 else None
        except Exception:
            return None

    def evidence_for(self, soc: str, dimension_id: str) -> list[Evidence]:
        out: list[Evidence] = []
        for endpoint in self.ENDPOINTS.get(dimension_id, []):
            data = self._detail(soc, endpoint)
            if not data:
                continue
            text = _flatten_onet(data, endpoint)
            if not text:
                continue
            url = f"https://www.onetonline.org/link/details/{soc}"
            for i, chunk in enumerate(chunk_text(text)):
                out.append(Evidence(url=url, source_id="onet", tier=Tier.A,
                                    title=f"O*NET {soc} - {endpoint}",
                                    text=chunk, language="en", chunk_index=i))
        return out


def _flatten_onet(data: dict, endpoint: str) -> str:
    """Turn O*NET JSON into citable plain text, preserving rating scales."""
    lines: list[str] = []
    for key in ("element", "task", "category", "job_zone", "level_required",
                "technology", "occupation"):
        values = data.get(key)
        if not values:
            continue
        if isinstance(values, dict):
            values = [values]
        for v in values:
            if not isinstance(v, dict):
                lines.append(f"- {v}")
                continue
            name = v.get("name") or v.get("title") or v.get("statement") or ""
            description = v.get("description", "")
            score = ""
            if isinstance(v.get("score"), dict):
                sc = v["score"]
                score = f" [{sc.get('scale', '')}: {sc.get('value', '')}]"
            elif v.get("percentage") is not None:
                score = f" [{v['percentage']}% of respondents]"
            examples = v.get("example", []) or []
            example_text = ""
            if examples:
                names = [e.get("name", "") for e in examples if isinstance(e, dict)]
                example_text = " Examples: " + ", ".join(n for n in names if n) + "."
            if name or description:
                lines.append(f"- {name}{score}: {description}{example_text}".strip())
    if not lines:
        return ""
    return f"Source: O*NET OnLine, endpoint {endpoint}.\n" + "\n".join(lines)


# =========================================================================
# ESCO (Tier A, public API, no credentials)
# =========================================================================
class EscoConnector:
    BASE = "https://ec.europa.eu/esco/api"

    def __init__(self, language: str = "es"):
        self.language = language
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT,
                                     "Accept": "application/json"})

    def search_occupation(self, term: str, limit: int = 5) -> list[dict]:
        try:
            resp = self.session.get(f"{self.BASE}/search", timeout=TIMEOUT, params={
                "text": term, "language": self.language,
                "type": "occupation", "limit": limit})
            resp.raise_for_status()
            return resp.json().get("_embedded", {}).get("results", [])
        except Exception:
            return []

    def occupation(self, uri: str) -> Optional[dict]:
        try:
            resp = self.session.get(f"{self.BASE}/resource/occupation", timeout=TIMEOUT,
                                    params={"uri": uri, "language": self.language})
            return resp.json() if resp.status_code == 200 else None
        except Exception:
            return None

    def evidence_for(self, uri: str, dimension_id: str) -> list[Evidence]:
        occ = self.occupation(uri)
        if not occ:
            return []
        title = occ.get("preferredLabel", {}).get(self.language, "") or occ.get("title", "")
        parts = [f"ESCO occupation: {title}", f"URI: {uri}"]

        description = occ.get("description", {}).get(self.language, {}).get("literal", "")
        if description:
            parts.append(f"Official description: {description}")

        # ESCO natively separates 'knowledge' from 'skill/competence' and
        # 'essential' from 'optional'. That is exactly what we need.
        relations = {"hasEssentialSkill": "ESSENTIAL", "hasOptionalSkill": "OPTIONAL"}
        wants_knowledge = dimension_id == "technical_skills_knowledge"
        wants_behavioral = dimension_id == "behavioral_competencies"
        wants_functions = dimension_id == "job_functions"

        for relation, label in relations.items():
            for skill in occ.get("_links", {}).get(relation, []):
                skill_label = skill.get("title", "")
                skill_type = (skill.get("skillType", "") or "").lower()
                is_knowledge = "knowledge" in skill_type
                if wants_knowledge and not (is_knowledge or "skill" in skill_type):
                    continue
                if wants_behavioral and is_knowledge:
                    continue
                subtype = "knowledge" if is_knowledge else "skill/competence"
                parts.append(f"- [{label}] ({subtype}) {skill_label}")

        if wants_functions:
            for group in occ.get("_links", {}).get("broaderIscoGroup", []):
                parts.append(f"- ISCO group: {group.get('title', '')}")

        text = "\n".join(parts)
        if len(text) < 200:
            return []
        url = f"https://esco.ec.europa.eu/es/classification/occupation?uri={uri}"
        return [Evidence(url=url, source_id="esco", tier=Tier.A,
                         title=f"ESCO - {title}", text=chunk,
                         language=self.language, chunk_index=i)
                for i, chunk in enumerate(chunk_text(text))]


# =========================================================================
# Web search (Tier A scraping + Tier B)
# =========================================================================
class WebSearch:
    """Configurable provider. Tavily by default (returns extracted content,
    saving a fetch round trip). Alternative: Serper (Google)."""

    def __init__(self, provider: str = "", store: EvidenceStore | None = None):
        self.provider = provider or os.getenv("ALETHEIA_SEARCH", "tavily")
        self.store = store
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def search(self, query: str, domains: list[str] | None = None,
               limit: int = 6) -> list[dict]:
        if self.provider == "tavily":
            return self._tavily(query, domains, limit)
        if self.provider == "serper":
            return self._serper(query, domains, limit)
        raise ValueError(f"Unsupported search provider: {self.provider}")

    def _tavily(self, query: str, domains, limit) -> list[dict]:
        key = os.getenv("TAVILY_API_KEY")
        if not key:
            return []
        payload: dict[str, Any] = {"api_key": key, "query": query,
                                   "max_results": limit,
                                   "search_depth": "advanced",
                                   "include_raw_content": True}
        if domains:
            payload["include_domains"] = domains
        try:
            resp = self.session.post("https://api.tavily.com/search",
                                     json=payload, timeout=60)
            resp.raise_for_status()
            return [{"url": r.get("url", ""), "title": r.get("title", ""),
                     "body": r.get("raw_content") or r.get("content", ""),
                     "date": r.get("published_date")}
                    for r in resp.json().get("results", [])]
        except Exception:
            return []

    def _serper(self, query: str, domains, limit) -> list[dict]:
        key = os.getenv("SERPER_API_KEY")
        if not key:
            return []
        if domains:
            query += " (" + " OR ".join(f"site:{d}" for d in domains) + ")"
        try:
            resp = self.session.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": key, "Content-Type": "application/json"},
                json={"q": query, "num": limit}, timeout=45)
            resp.raise_for_status()
            return [{"url": r.get("link", ""), "title": r.get("title", ""),
                     "body": "", "date": r.get("date")}
                    for r in resp.json().get("organic", [])]
        except Exception:
            return []

    def fetch(self, url: str) -> tuple[str, str]:
        """Return (title, text). Uses the store cache when the URL was seen before."""
        if self.store:
            cached = self.store.cached_page(url)
            if cached and cached["status"] == 200:
                return cached["title"] or "", cached["body"] or ""
        try:
            resp = self.session.get(url, timeout=TIMEOUT)
            title, body = "", ""
            if resp.status_code == 200:
                title, body = _html_to_text(resp.text)
            if self.store:
                self.store.cache_page(url, "", "", title, body, resp.status_code)
            time.sleep(0.6)   # politeness
            return title, body
        except Exception:
            if self.store:
                self.store.cache_page(url, "", "", "", "", 0)
            return "", ""


def _html_to_text(html: str) -> tuple[str, str]:
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return "", " ".join(re.sub(r"<[^>]+>", " ", html).split())
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header",
                     "form", "noscript", "aside"]):
        tag.decompose()
    title = soup.title.get_text(strip=True) if soup.title else ""
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = re.sub(r"\n{3,}", "\n\n", main.get_text("\n", strip=True))
    return title, text


def results_to_evidence(results: list[dict], source_id: str, tier: Tier,
                        searcher: WebSearch,
                        max_chunks_per_url: int = 4) -> list[Evidence]:
    out: list[Evidence] = []
    for result in results:
        url = result.get("url", "")
        if not url:
            continue
        body = result.get("body") or ""
        title = result.get("title", "")
        if len(body) < 400:
            fetched_title, body = searcher.fetch(url)
            title = title or fetched_title
        if len(body) < 400:
            continue
        published = None
        if result.get("date"):
            try:
                published = date.fromisoformat(str(result["date"])[:10])
            except Exception:
                published = None
        for i, chunk in enumerate(chunk_text(body)[:max_chunks_per_url]):
            out.append(Evidence(url=url, source_id=source_id, tier=tier, title=title,
                                text=chunk, published_on=published, chunk_index=i))
    return out


# =========================================================================
def build_onet_connector(sqlite_path: str = "out/onet.db"):
    """
    Pick the O*NET connector automatically:
      1. local database ingested -> ONetLocalConnector  (recommended)
      2. API credentials present -> ONetApiConnector
      3. nothing                 -> inactive API connector; pipeline falls back
                                    to web search over onetonline.org
    Lazy import avoids the web <-> onet_db cycle.
    """
    from pathlib import Path
    if Path(sqlite_path).exists():
        from .onet_db import ONetLocalConnector
        connector = ONetLocalConnector(sqlite_path=sqlite_path)
        if connector.active:
            return connector
    return ONetApiConnector()
