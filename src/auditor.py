"""Core 6-dimension GEO & AI Search Readiness audit engine.

Designed with zero mandatory third-party dependencies so it runs identically in:
  - Apify Docker containers (using httpx when installed for HTTP/2 speed)
  - Standalone Python 3.10+ local environments & CI unit tests (urllib + html.parser)

CLI quick test:
    python -m src.auditor https://amakerc.github.io/agentguard-cli/
"""

from __future__ import annotations

import dataclasses
import datetime
import gzip
import html as html_lib
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import httpx  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    httpx = None  # type: ignore[assignment]

DEFAULT_USER_AGENT = "SelfLoop-GEO-Auditor/1.0 (+https://apify.com)"

# Exact 12 AI crawlers tracked in robots.txt matrix
AI_CRAWLERS: List[str] = [
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-Web",
    "PerplexityBot",
    "Google-Extended",
    "Applebot-Extended",
    "CCBot",
    "Bytespider",
    "Meta-ExternalAgent",
    "Amazonbot",
]

# High-impact AI search/citation crawlers (blocking these directly hurts AI visibility)
CRITICAL_AI_SEARCH_BOTS = {
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "PerplexityBot",
    "Google-Extended",
}

RECOMMENDED_SCHEMA_TYPES = [
    "Organization",
    "WebSite",
    "SoftwareApplication",
    "Product",
    "FAQPage",
    "Article",
]


@dataclasses.dataclass
class FetchResponse:
    url: str
    final_url: str
    status: int
    headers: Dict[str, str]
    text: str
    raw_bytes: int
    ttfb_ms: int
    error: Optional[str] = None


FetcherFn = Callable[[str, int, str], FetchResponse]


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    if not re.match(r"^https?://", cleaned, re.IGNORECASE):
        cleaned = "https://" + cleaned
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    return urllib.parse.urlunsplit((scheme, netloc, path, parsed.query, ""))


def extract_origin(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def extract_domain(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def _decode_body(raw: bytes, headers: Dict[str, str]) -> str:
    enc = headers.get("content-encoding", "").lower()
    data = raw
    try:
        if "gzip" in enc:
            data = gzip.decompress(raw)
        elif "deflate" in enc:
            data = zlib.decompress(raw)
    except Exception:  # noqa: BLE001
        data = raw
    ct = headers.get("content-type", "")
    m = re.search(r"charset=([A-Za-z0-9_\-]+)", ct, re.IGNORECASE)
    charset = m.group(1) if m else "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def default_fetch(url: str, timeout_secs: int = 15, user_agent: str = DEFAULT_USER_AGENT) -> FetchResponse:
    """Fetch a URL via httpx (if installed) or stdlib urllib without throwing uncaught exceptions."""
    req_headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en-US,en;q=0.9",
    }
    t0 = time.perf_counter()

    if httpx is not None:
        try:
            with httpx.Client(follow_redirects=True, timeout=float(timeout_secs)) as client:
                resp = client.get(url, headers=req_headers)
            ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            raw_content = resp.content
            return FetchResponse(
                url=url,
                final_url=str(resp.url),
                status=int(resp.status_code),
                headers=hdrs,
                text=resp.text,
                raw_bytes=len(raw_content),
                ttfb_ms=ttfb_ms,
                error=None,
            )
        except Exception as exc:  # noqa: BLE001
            ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
            return FetchResponse(
                url=url,
                final_url=url,
                status=0,
                headers={},
                text="",
                raw_bytes=0,
                ttfb_ms=ttfb_ms,
                error=f"{type(exc).__name__}: {exc}",
            )

    req = urllib.request.Request(url, headers=req_headers, method="GET")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_secs), context=ctx) as resp:
            raw = resp.read(2_500_000)
            ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            text = _decode_body(raw, hdrs)
            return FetchResponse(
                url=url,
                final_url=resp.geturl(),
                status=int(getattr(resp, "status", 200)),
                headers=hdrs,
                text=text,
                raw_bytes=len(raw),
                ttfb_ms=ttfb_ms,
                error=None,
            )
    except urllib.error.HTTPError as exc:
        ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
        hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        try:
            raw = exc.read(500_000)
        except Exception:  # noqa: BLE001
            raw = b""
        return FetchResponse(
            url=url,
            final_url=exc.geturl() or url,
            status=int(exc.code),
            headers=hdrs,
            text=_decode_body(raw, hdrs),
            raw_bytes=len(raw),
            ttfb_ms=ttfb_ms,
            error=f"HTTP {exc.code}: {exc.reason}",
        )
    except Exception as exc:  # noqa: BLE001
        ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
        return FetchResponse(
            url=url,
            final_url=url,
            status=0,
            headers={},
            text="",
            raw_bytes=0,
            ttfb_ms=ttfb_ms,
            error=f"{type(exc).__name__}: {exc}",
        )


# ---------------------------------------------------------------------------
# 1. Robots.txt & 12 AI Crawlers Matrix
# ---------------------------------------------------------------------------

def _robots_rule_matches(pattern: str, path: str) -> int:
    """Return matched rule length if pattern matches path, else -1 (RFC 9309 semantics)."""
    if pattern == "":
        return -1
    end_anchor = pattern.endswith("$")
    pat = pattern[:-1] if end_anchor else pattern
    escaped = re.escape(pat).replace(r"\*", ".*")
    regex = "^" + escaped + ("$" if end_anchor else "")
    try:
        if re.match(regex, path):
            return len(pattern)
    except re.error:
        if path.startswith(pat):
            return len(pattern)
    return -1


def parse_robots_txt(robots_text: str, path: str = "/") -> Dict[str, Any]:
    """Parse robots.txt and evaluate access for all 12 AI crawlers."""
    groups: List[Dict[str, Any]] = []
    sitemaps: List[str] = []
    current_agents: List[str] = []
    current_rules: List[Tuple[str, str]] = []
    current_delay: Optional[float] = None
    seen_rule_in_group = False

    def _flush() -> None:
        nonlocal current_agents, current_rules, current_delay, seen_rule_in_group
        if current_agents:
            groups.append(
                {
                    "agents": [a.lower() for a in current_agents],
                    "rules": list(current_rules),
                    "crawl_delay": current_delay,
                }
            )
        current_agents = []
        current_rules = []
        current_delay = None
        seen_rule_in_group = False

    for raw_line in (robots_text or "").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = line.split(":", 1)
        key = field.strip().lower()
        val = value.strip()

        if key == "sitemap" and val:
            if val not in sitemaps:
                sitemaps.append(val)
            continue

        if key == "user-agent":
            if seen_rule_in_group:
                _flush()
            if val:
                current_agents.append(val)
        elif key in ("disallow", "allow"):
            if current_agents:
                seen_rule_in_group = True
                current_rules.append((key, val))
        elif key == "crawl-delay":
            if current_agents:
                seen_rule_in_group = True
                try:
                    current_delay = float(val)
                except ValueError:
                    pass

    _flush()

    bots_status: Dict[str, str] = {}
    crawl_delays: Dict[str, float] = {}

    for bot in AI_CRAWLERS:
        bot_lower = bot.lower()
        exact_rules: List[Tuple[str, str]] = []
        wild_rules: List[Tuple[str, str]] = []
        bot_delay: Optional[float] = None
        wild_delay: Optional[float] = None

        for grp in groups:
            if bot_lower in grp["agents"]:
                exact_rules.extend(grp["rules"])
                if grp["crawl_delay"] is not None:
                    bot_delay = grp["crawl_delay"]
            elif "*" in grp["agents"]:
                wild_rules.extend(grp["rules"])
                if grp["crawl_delay"] is not None:
                    wild_delay = grp["crawl_delay"]

        active_rules = exact_rules if exact_rules else wild_rules
        active_delay = bot_delay if exact_rules else wild_delay
        if active_delay is not None:
            crawl_delays[bot] = active_delay

        best_allow = -1
        best_disallow = -1
        for directive, pattern in active_rules:
            if directive == "disallow" and pattern == "":
                # Empty Disallow explicitly allows everything
                best_allow = max(best_allow, 0)
                continue
            matched_len = _robots_rule_matches(pattern, path or "/")
            if matched_len >= 0:
                if directive == "allow":
                    best_allow = max(best_allow, matched_len)
                else:
                    best_disallow = max(best_disallow, matched_len)

        if best_disallow > best_allow:
            bots_status[bot] = "blocked"
        else:
            bots_status[bot] = "allowed"

    blocked_critical = [b for b in AI_CRAWLERS if b in CRITICAL_AI_SEARCH_BOTS and bots_status[b] == "blocked"]
    blocked_all = [b for b in AI_CRAWLERS if bots_status[b] == "blocked"]

    return {
        "bots": bots_status,
        "crawlDelays": crawl_delays,
        "sitemaps": sitemaps,
        "blockedCriticalAiSearchBots": blocked_critical,
        "blockedBotCount": len(blocked_all),
        "allowedBotCount": len(AI_CRAWLERS) - len(blocked_all),
    }


# ---------------------------------------------------------------------------
# 2. HTML Parser (Metadata, JSON-LD, Headings, Links, SPA & Clean Markdown)
# ---------------------------------------------------------------------------

class PageContentParser(HTMLParser):
    """Single-pass stdlib HTML parser extracting SEO, JSON-LD, SPA signals & clean RAG Markdown."""

    SKIP_TEXT_TAGS = {"script", "style", "noscript", "svg", "template"}
    SKIP_MD_TAGS = {"script", "style", "noscript", "svg", "template", "nav", "footer", "aside"}

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.html_lang: str = ""
        self.title: str = ""
        self.meta_description: str = ""
        self.meta_robots: str = ""
        self.canonical_url: str = ""
        self.og_tags: Dict[str, str] = {}
        self.twitter_tags: Dict[str, str] = {}
        self.json_ld_raw: List[str] = []
        self.headings: Dict[str, List[str]] = {"h1": [], "h2": [], "h3": []}
        self.links: List[Dict[str, str]] = []
        self.noscript_chunks: List[str] = []
        self.visible_chunks: List[str] = []
        self.has_tables_or_lists: bool = False
        self.has_details_faq: bool = False
        self.spa_root_markers: bool = False

        # Internal state
        self._in_title = False
        self._in_json_ld = False
        self._json_ld_buf: List[str] = []
        self._in_heading: Optional[str] = None
        self._heading_buf: List[str] = []
        self._in_anchor_href: Optional[str] = None
        self._anchor_buf: List[str] = []
        self._skip_text_depth = 0
        self._in_noscript = False
        self._skip_md_depth = 0
        self._md_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "html" and attr_map.get("lang"):
            self.html_lang = attr_map["lang"].strip()
        elif t == "title":
            self._in_title = True
        elif t == "meta":
            name = attr_map.get("name", "").lower().strip()
            prop = attr_map.get("property", "").lower().strip()
            content = attr_map.get("content", "").strip()
            if name == "description" and content and not self.meta_description:
                self.meta_description = content
            elif name == "robots" and content:
                self.meta_robots = (self.meta_robots + ", " + content).strip(", ")
            if prop.startswith("og:") and content:
                self.og_tags[prop] = content
            if (name.startswith("twitter:") or prop.startswith("twitter:")) and content:
                self.twitter_tags[name or prop] = content
        elif t == "link":
            rel = attr_map.get("rel", "").lower()
            href = attr_map.get("href", "").strip()
            if "canonical" in rel.split() and href and not self.canonical_url:
                self.canonical_url = urllib.parse.urljoin(self.base_url, href)
        elif t == "script":
            stype = attr_map.get("type", "").lower()
            if "ld+json" in stype:
                self._in_json_ld = True
                self._json_ld_buf = []
            self._skip_text_depth += 1
            self._skip_md_depth += 1
            return
        elif t == "noscript":
            self._in_noscript = True
            self._skip_text_depth += 1
            self._skip_md_depth += 1
            return
        elif t in self.SKIP_TEXT_TAGS:
            self._skip_text_depth += 1
            self._skip_md_depth += 1
            return
        elif t in self.SKIP_MD_TAGS:
            self._skip_md_depth += 1

        if t == "div" and attr_map.get("id", "").lower() in ("root", "app", "__next", "__nuxt"):
            self.spa_root_markers = True
        if t in ("ul", "ol", "table"):
            self.has_tables_or_lists = True
        if t in ("details", "summary"):
            self.has_details_faq = True

        if t in ("h1", "h2", "h3"):
            self._in_heading = t
            self._heading_buf = []
            if self._skip_md_depth == 0:
                prefix = {"h1": "\n# ", "h2": "\n## ", "h3": "\n### "}[t]
                self._md_parts.append(prefix)
        elif t == "p" and self._skip_md_depth == 0:
            self._md_parts.append("\n\n")
        elif t == "br" and self._skip_md_depth == 0:
            self._md_parts.append("\n")
        elif t == "li" and self._skip_md_depth == 0:
            self._md_parts.append("\n- ")
        elif t == "blockquote" and self._skip_md_depth == 0:
            self._md_parts.append("\n> ")
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                self._in_anchor_href = urllib.parse.urljoin(self.base_url, href)
                self._anchor_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "script":
            if self._in_json_ld:
                raw_block = "".join(self._json_ld_buf).strip()
                if raw_block:
                    self.json_ld_raw.append(raw_block)
                self._in_json_ld = False
                self._json_ld_buf = []
            self._skip_text_depth = max(0, self._skip_text_depth - 1)
            self._skip_md_depth = max(0, self._skip_md_depth - 1)
        elif t == "noscript":
            self._in_noscript = False
            self._skip_text_depth = max(0, self._skip_text_depth - 1)
            self._skip_md_depth = max(0, self._skip_md_depth - 1)
        elif t in self.SKIP_TEXT_TAGS:
            self._skip_text_depth = max(0, self._skip_text_depth - 1)
            self._skip_md_depth = max(0, self._skip_md_depth - 1)
        elif t in self.SKIP_MD_TAGS:
            self._skip_md_depth = max(0, self._skip_md_depth - 1)

        if t in ("h1", "h2", "h3") and self._in_heading == t:
            txt = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if txt:
                self.headings[t].append(txt)
            self._in_heading = None
            self._heading_buf = []
            if self._skip_md_depth == 0:
                self._md_parts.append("\n")
        elif t == "a" and self._in_anchor_href is not None:
            label = re.sub(r"\s+", " ", "".join(self._anchor_buf)).strip()
            self.links.append({"url": self._in_anchor_href, "text": label})
            self._in_anchor_href = None
            self._anchor_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_json_ld:
            self._json_ld_buf.append(data)
            return
        if self._in_noscript:
            self.noscript_chunks.append(data)
            return
        if self._skip_text_depth == 0:
            cleaned = re.sub(r"\s+", " ", data)
            if cleaned.strip():
                self.visible_chunks.append(cleaned.strip())
            if self._in_heading:
                self._heading_buf.append(data)
            if self._in_anchor_href is not None:
                self._anchor_buf.append(data)
            if self._skip_md_depth == 0 and cleaned.strip():
                self._md_parts.append(cleaned.strip() + " ")

    def get_visible_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.visible_chunks)).strip()

    def get_clean_markdown(self) -> str:
        raw_md = "".join(self._md_parts)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_md.splitlines()]
        collapsed: List[str] = []
        blank = False
        for ln in lines:
            if not ln:
                if not blank and collapsed:
                    collapsed.append("")
                blank = True
            else:
                collapsed.append(ln)
                blank = False
        return "\n".join(collapsed).strip()


# ---------------------------------------------------------------------------
# 3. JSON-LD & llms.txt Evaluation + Auto-Fix Generators
# ---------------------------------------------------------------------------

def evaluate_json_ld(raw_blocks: List[str]) -> Dict[str, Any]:
    detected_types: List[str] = []
    valid_count = 0
    invalid_count = 0

    def _collect_types(obj: Any) -> None:
        if isinstance(obj, dict):
            t = obj.get("@type")
            if isinstance(t, str) and t and t not in detected_types:
                detected_types.append(t)
            elif isinstance(t, list):
                for item in t:
                    if isinstance(item, str) and item and item not in detected_types:
                        detected_types.append(item)
            if "@graph" in obj:
                _collect_types(obj["@graph"])
        elif isinstance(obj, list):
            for el in obj:
                _collect_types(el)

    for block in raw_blocks:
        try:
            parsed = json.loads(html_lib.unescape(block))
            valid_count += 1
            _collect_types(parsed)
        except Exception:  # noqa: BLE001
            invalid_count += 1

    missing = [t for t in RECOMMENDED_SCHEMA_TYPES if t not in detected_types]
    return {
        "jsonLdCount": valid_count,
        "invalidJsonLdCount": invalid_count,
        "detectedTypes": detected_types,
        "missingRecommendedTypes": missing,
    }


def evaluate_llms_txt(llms_resp: FetchResponse, llms_full_resp: FetchResponse) -> Dict[str, Any]:
    def _is_valid_text_manifest(resp: FetchResponse) -> bool:
        if resp.status != 200 or not resp.text.strip():
            return False
        ct = resp.headers.get("content-type", "").lower()
        sample = resp.text.lstrip()[:200].lower()
        if "text/html" in ct or sample.startswith("<!doctype html") or sample.startswith("<html"):
            return False
        return len(resp.text.strip()) >= 20

    exists = _is_valid_text_manifest(llms_resp)
    full_exists = _is_valid_text_manifest(llms_full_resp)

    has_h1 = False
    has_blockquote = False
    has_sections = False
    link_count = 0
    spec_compliant = False

    if exists:
        body = llms_resp.text
        has_h1 = bool(re.search(r"(?m)^#\s+\S+", body))
        has_blockquote = bool(re.search(r"(?m)^>\s+\S+", body))
        has_sections = bool(re.search(r"(?m)^##\s+\S+", body))
        link_count = len(re.findall(r"\[[^\]]+\]\(https?://[^\)]+\)", body))
        spec_compliant = has_h1 and has_blockquote and (has_sections or link_count >= 1)

    score = 0
    if exists:
        score += 40
        if has_h1:
            score += 15
        if has_blockquote:
            score += 15
        if has_sections:
            score += 10
        if link_count >= 1:
            score += 10
    if full_exists:
        score += 10

    return {
        "exists": exists,
        "llmsFullExists": full_exists,
        "specCompliant": spec_compliant,
        "hasH1": has_h1,
        "hasBlockquote": has_blockquote,
        "hasSections": has_sections,
        "linkCount": link_count,
        "score": min(100, score),
    }


def generate_llms_txt_draft(
    url: str,
    domain: str,
    title: str,
    description: str,
    links: List[Dict[str, str]],
    sitemap_urls: List[str],
    headings_h2: List[str],
) -> str:
    """Generate a ready-to-deploy llmstxt.org compliant llms.txt draft."""
    origin = extract_origin(url)
    site_name = (title.split("|")[0].split("—")[0].split(" - ")[0].strip() if title else "") or domain
    summary = description.strip() or f"Official web resource and documentation for {site_name} ({domain})."

    # Collect deduplicated same-origin links
    seen_urls = {url.rstrip("/"), origin.rstrip("/")}
    core_links: List[Tuple[str, str]] = []
    for item in links:
        u = item.get("url", "").split("#")[0].strip()
        lbl = item.get("text", "").strip()
        if not u or not u.startswith(origin):
            continue
        if u.rstrip("/") in seen_urls:
            continue
        if any(u.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".svg", ".css", ".js", ".ico", ".pdf")):
            continue
        seen_urls.add(u.rstrip("/"))
        clean_lbl = lbl[:70] if lbl else urllib.parse.urlsplit(u).path.strip("/") or "Page"
        core_links.append((clean_lbl, u))
        if len(core_links) >= 12:
            break

    for su in sitemap_urls:
        clean_su = su.strip()
        if clean_su.startswith(origin) and clean_su.rstrip("/") not in seen_urls and len(core_links) < 15:
            seen_urls.add(clean_su.rstrip("/"))
            slug = urllib.parse.urlsplit(clean_su).path.strip("/") or "Overview"
            core_links.append((slug, clean_su))

    lines = [
        f"# {site_name}",
        "",
        f"> {summary}",
        "",
        "## Primary Entry Points",
        f"- [Homepage]({url}): Main landing page for {site_name}.",
    ]
    for lbl, link_url in core_links:
        lines.append(f"- [{lbl}]({link_url})")

    if headings_h2:
        lines.extend(["", "## Key Topics Covered"])
        for h in headings_h2[:8]:
            lines.append(f"- {h}")

    lines.extend(
        [
            "",
            "## Optional & Machine-Readable Resources",
            f"- [Robots Policy]({origin}/robots.txt): AI crawler access directives.",
            f"- [Sitemap]({origin}/sitemap.xml): XML sitemap for automated indexing.",
            "",
        ]
    )
    return "\n".join(lines)


def generate_jsonld_patch(
    url: str,
    domain: str,
    title: str,
    description: str,
    detected_types: List[str],
    has_faq: bool,
) -> Dict[str, Any]:
    site_name = (title.split("|")[0].split("—")[0].split(" - ")[0].strip() if title else "") or domain
    desc = description.strip() or f"{site_name} official website."
    graph: List[Dict[str, Any]] = []

    if "Organization" not in detected_types:
        graph.append(
            {
                "@type": "Organization",
                "name": site_name,
                "url": extract_origin(url),
            }
        )
    if "WebSite" not in detected_types:
        graph.append(
            {
                "@type": "WebSite",
                "name": site_name,
                "url": extract_origin(url),
                "description": desc,
            }
        )
    if "SoftwareApplication" not in detected_types and "Product" not in detected_types:
        graph.append(
            {
                "@type": "SoftwareApplication",
                "name": site_name,
                "url": url,
                "applicationCategory": "DeveloperApplication",
                "description": desc,
            }
        )
    if "FAQPage" not in detected_types and has_faq:
        graph.append(
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": f"What is {site_name}?",
                        "acceptedAnswer": {"@type": "Answer", "text": desc},
                    }
                ],
            }
        )

    if len(graph) == 1:
        return {"@context": "https://schema.org", **graph[0]}
    if not graph:
        return {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": site_name,
            "url": extract_origin(url),
            "description": desc,
        }
    return {"@context": "https://schema.org", "@graph": graph}


def parse_sitemap_urls(sitemap_text: str, limit: int = 50) -> List[str]:
    if not sitemap_text:
        return []
    locs = re.findall(r"<loc>\s*(https?://[^<\s]+)\s*</loc>", sitemap_text, re.IGNORECASE)
    deduped: List[str] = []
    seen = set()
    for loc in locs:
        u = html_lib.unescape(loc).strip()
        if u not in seen:
            seen.add(u)
            deduped.append(u)
        if len(deduped) >= limit:
            break
    return deduped


# ---------------------------------------------------------------------------
# 4. End-to-End Single Site GEO Auditor
# ---------------------------------------------------------------------------

def score_to_grade(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    if score >= 45:
        return "D"
    return "F"


def audit_site(
    raw_url: str,
    *,
    max_pages_per_site: int = 1,
    generate_llms_txt: bool = True,
    extract_markdown: bool = False,
    check_ai_crawlers: bool = True,
    timeout_secs: int = 15,
    user_agent: str = DEFAULT_USER_AGENT,
    fetcher: Optional[FetcherFn] = None,
) -> Dict[str, Any]:
    """Run full 6-dimension GEO & AI Search Readiness audit on a target URL."""
    fetch = fetcher or default_fetch
    url = normalize_url(raw_url)
    domain = extract_domain(url)
    origin = extract_origin(url)
    audited_at = utc_now_iso()

    page_resp = fetch(url, timeout_secs, user_agent)
    if page_resp.status == 0 or page_resp.status >= 400:
        return {
            "url": url,
            "domain": domain,
            "auditedAt": audited_at,
            "success": False,
            "httpStatus": page_resp.status,
            "ttfbMs": page_resp.ttfb_ms,
            "errorReason": page_resp.error or f"HTTP {page_resp.status}",
            "overallScore": 0,
            "grade": "F",
            "extraPagesAudited": 0,
            "llmsTxtDraft": None,
            "recommendations": [
                {
                    "priority": "P0",
                    "category": "availability",
                    "issue": f"Target URL returned HTTP {page_resp.status} ({page_resp.error or 'unreachable'})",
                    "impact": "Blocks all AI search crawlers and users",
                    "fix": "Ensure the URL responds with HTTP 200 OK over HTTPS without blocking polite bots.",
                }
            ],
        }

    final_url = page_resp.final_url or url
    final_origin = extract_origin(final_url)
    final_path = urllib.parse.urlsplit(final_url).path or "/"

    parser = PageContentParser(final_url)
    parser.feed(page_resp.text)
    parser.close()

    title = re.sub(r"\s+", " ", parser.title).strip()
    description = parser.meta_description.strip()
    visible_text = parser.get_visible_text()
    visible_chars = len(visible_text)
    raw_html_bytes = max(page_resp.raw_bytes, len(page_resp.text.encode("utf-8", errors="ignore")))
    snr = round(visible_chars / max(raw_html_bytes, 1), 4)
    est_tokens = max(0, visible_chars // 4)
    clean_md = parser.get_clean_markdown()

    # Dimension 1: AI Crawlers (robots.txt + X-Robots-Tag + meta robots)
    robots_url = f"{final_origin}/robots.txt"
    robots_found = False
    robots_sitemaps: List[str] = []
    x_robots_tag = page_resp.headers.get("x-robots-tag")
    robots_directives_combined = f"{x_robots_tag or ''} {parser.meta_robots}".lower()
    has_noindex_or_noai = any(tok in robots_directives_combined for tok in ("noindex", "noai", "noimageai"))

    if check_ai_crawlers:
        robots_resp = fetch(robots_url, timeout_secs, user_agent)
        robots_found = (
            robots_resp.status == 200
            and "text/html" not in robots_resp.headers.get("content-type", "").lower()
            and not robots_resp.text.lstrip()[:100].lower().startswith(("<!doctype html", "<html"))
        )
        robots_eval = parse_robots_txt(robots_resp.text if robots_found else "", path=final_path)
        robots_sitemaps = robots_eval["sitemaps"]
        crawler_score = 100
        if not robots_found:
            crawler_score -= 8
        crawler_score -= len(robots_eval["blockedCriticalAiSearchBots"]) * 18
        non_critical_blocked = robots_eval["blockedBotCount"] - len(robots_eval["blockedCriticalAiSearchBots"])
        crawler_score -= max(0, non_critical_blocked) * 5
        if has_noindex_or_noai:
            crawler_score -= 30
        crawler_score = max(0, min(100, crawler_score))
    else:
        robots_eval = {
            "bots": {b: "unchecked" for b in AI_CRAWLERS},
            "crawlDelays": {},
            "sitemaps": [],
            "blockedCriticalAiSearchBots": [],
            "blockedBotCount": 0,
            "allowedBotCount": len(AI_CRAWLERS),
        }
        crawler_score = 80 if not has_noindex_or_noai else 40

    # Dimension 2: /llms.txt & /llms-full.txt
    llms_resp = fetch(f"{final_origin}/llms.txt", timeout_secs, user_agent)
    llms_full_resp = fetch(f"{final_origin}/llms-full.txt", timeout_secs, user_agent)
    llms_eval = evaluate_llms_txt(llms_resp, llms_full_resp)
    llms_score = llms_eval["score"]

    # Dimension 3: JSON-LD / Schema.org
    schema_eval = evaluate_json_ld(parser.json_ld_raw)
    schema_score = 0
    if schema_eval["jsonLdCount"] > 0:
        schema_score += 45
        core_types = {"Organization", "WebSite", "SoftwareApplication", "Product"}
        if any(t in core_types for t in schema_eval["detectedTypes"]):
            schema_score += 30
        if len(schema_eval["detectedTypes"]) >= 2:
            schema_score += 15
        if any(t in {"FAQPage", "Article", "HowTo"} for t in schema_eval["detectedTypes"]):
            schema_score += 10
    if schema_eval["invalidJsonLdCount"] > 0:
        schema_score = max(0, schema_score - 20)
    schema_score = min(100, schema_score)

    # Dimension 4: AI Citability & Empty-SPA Risk
    noscript_text = " ".join(parser.noscript_chunks).lower()
    noscript_js_warning = any(k in noscript_text for k in ("enable javascript", "requires javascript", "turn on javascript"))
    is_likely_empty_spa = (
        visible_chars < 250
        and (parser.spa_root_markers or noscript_js_warning or (raw_html_bytes > 2000 and snr < 0.02))
    )
    h1_count = len(parser.headings["h1"])
    h2_count = len(parser.headings["h2"])
    h3_count = len(parser.headings["h3"])
    has_faq_blocks = parser.has_details_faq or any(
        "?" in h or "faq" in h.lower() for h in (parser.headings["h2"] + parser.headings["h3"])
    )
    numeric_facts = len(re.findall(r"\b\d+(?:\.\d+)?(?:%|\+|x|ms|s|k|m|\$)\b", visible_text, re.IGNORECASE))

    citability_score = 0
    if not is_likely_empty_spa:
        citability_score += 35
    if visible_chars >= 600:
        citability_score += 20
    elif visible_chars >= 250:
        citability_score += 10
    if h1_count == 1:
        citability_score += 15
    elif h1_count > 1:
        citability_score += 8
    if h2_count >= 2:
        citability_score += 10
    if parser.has_tables_or_lists:
        citability_score += 10
    if has_faq_blocks or numeric_facts >= 3:
        citability_score += 10
    if is_likely_empty_spa:
        citability_score = min(citability_score, 25)
    citability_score = max(0, min(100, citability_score))

    # Dimension 5: Core Technical SEO + Sitemap
    sitemap_candidates = robots_sitemaps + [f"{final_origin}/sitemap.xml"]
    sitemap_found = False
    sitemap_urls: List[str] = []
    for sm_url in sitemap_candidates[:2]:
        sm_resp = fetch(sm_url, timeout_secs, user_agent)
        if sm_resp.status == 200 and "<loc>" in sm_resp.text.lower():
            sitemap_found = True
            sitemap_urls = parse_sitemap_urls(sm_resp.text, limit=50)
            break

    https_enabled = final_url.lower().startswith("https://")
    tech_score = 0
    if https_enabled:
        tech_score += 20
    if page_resp.status == 200:
        tech_score += 20
    if page_resp.ttfb_ms <= 1000:
        tech_score += 15
    elif page_resp.ttfb_ms <= 2500:
        tech_score += 8
    if 15 <= len(title) <= 75:
        tech_score += 15
    elif title:
        tech_score += 8
    if 50 <= len(description) <= 175:
        tech_score += 15
    elif description:
        tech_score += 8
    if parser.canonical_url:
        tech_score += 5
    if sitemap_found:
        tech_score += 10
    tech_score = min(100, tech_score)

    # Dimension 6: Entity Metadata & Machine-Readable Signals (OG / Twitter / Lang / Clean Structure)
    has_og = bool(parser.og_tags.get("og:title") or parser.og_tags.get("og:description"))
    has_og_image = bool(parser.og_tags.get("og:image"))
    has_twitter = bool(parser.twitter_tags.get("twitter:card") or parser.twitter_tags.get("twitter:title"))
    metadata_score = 0
    if has_og:
        metadata_score += 35
    if has_og_image:
        metadata_score += 15
    if has_twitter:
        metadata_score += 20
    if parser.html_lang:
        metadata_score += 15
    if len(clean_md) >= 200:
        metadata_score += 15
    metadata_score = min(100, metadata_score)

    # Weighted Overall GEO Score (weights sum strictly to 1.00)
    overall_score = int(
        round(
            0.25 * crawler_score
            + 0.20 * llms_score
            + 0.20 * schema_score
            + 0.15 * citability_score
            + 0.10 * tech_score
            + 0.10 * metadata_score
        )
    )
    overall_score = max(0, min(100, overall_score))
    grade = score_to_grade(overall_score)

    # Auto-generated fix artifacts
    llms_draft: Optional[str] = None
    if generate_llms_txt:
        llms_draft = generate_llms_txt_draft(
            url=final_url,
            domain=domain,
            title=title,
            description=description,
            links=parser.links,
            sitemap_urls=sitemap_urls,
            headings_h2=parser.headings["h2"],
        )

    jsonld_patch = generate_jsonld_patch(
        url=final_url,
        domain=domain,
        title=title,
        description=description,
        detected_types=schema_eval["detectedTypes"],
        has_faq=has_faq_blocks,
    )

    # Prioritized recommendations
    recs: List[Dict[str, str]] = []
    if robots_eval["blockedCriticalAiSearchBots"]:
        blocked_str = ", ".join(robots_eval["blockedCriticalAiSearchBots"])
        recs.append(
            {
                "priority": "P0",
                "category": "ai_crawlers",
                "issue": f"Critical AI search crawlers blocked in robots.txt: {blocked_str}",
                "impact": "+15 to +25 GEO score",
                "fix": f"Allow {blocked_str} in {final_origin}/robots.txt so ChatGPT, Claude & Perplexity can index your site.",
            }
        )
    if has_noindex_or_noai:
        recs.append(
            {
                "priority": "P0",
                "category": "ai_crawlers",
                "issue": f"Page sends restrictive robots directive ({robots_directives_combined.strip()})",
                "impact": "+10 to +20 GEO score",
                "fix": "Remove noindex/noai directives on public marketing and documentation pages.",
            }
        )
    if is_likely_empty_spa:
        recs.append(
            {
                "priority": "P0",
                "category": "citability",
                "issue": "Likely client-side SPA empty shell (<250 visible chars in raw HTML)",
                "impact": "+12 GEO score & major AI citation lift",
                "fix": "Enable SSR / SSG / pre-rendering so AI crawlers receive full semantic HTML without executing JavaScript.",
            }
        )
    if not llms_eval["exists"]:
        recs.append(
            {
                "priority": "P0",
                "category": "llms_txt",
                "issue": "Missing /llms.txt root manifest",
                "impact": "+18 to +20 GEO score",
                "fix": f"Publish the auto-generated llms.txt draft at {final_origin}/llms.txt (following llmstxt.org).",
            }
        )
    elif not llms_eval["specCompliant"]:
        recs.append(
            {
                "priority": "P1",
                "category": "llms_txt",
                "issue": "/llms.txt exists but is missing llmstxt.org H1, blockquote summary, or link sections",
                "impact": "+8 GEO score",
                "fix": "Format /llms.txt with `# Site Name`, `> Summary`, and `## Sections` containing Markdown links.",
            }
        )
    if schema_eval["jsonLdCount"] == 0:
        recs.append(
            {
                "priority": "P1",
                "category": "structured_data",
                "issue": "No Schema.org JSON-LD structured data detected",
                "impact": "+15 to +20 GEO score",
                "fix": "Embed structuredData.recommendedJsonLdPatch inside <head> as <script type=\"application/ld+json\">.",
            }
        )
    elif len(schema_eval["detectedTypes"]) < 2:
        recs.append(
            {
                "priority": "P2",
                "category": "structured_data",
                "issue": f"Limited JSON-LD coverage (only {', '.join(schema_eval['detectedTypes'])})",
                "impact": "+6 GEO score",
                "fix": "Add complementary SoftwareApplication, Product, or FAQPage schema markup.",
            }
        )
    if not sitemap_found:
        recs.append(
            {
                "priority": "P2",
                "category": "technical_seo",
                "issue": "No XML sitemap discovered at /sitemap.xml or robots.txt",
                "impact": "+2 GEO score & faster discovery",
                "fix": f"Publish an XML sitemap at {final_origin}/sitemap.xml and declare `Sitemap:` in robots.txt.",
            }
        )
    if not has_og or not has_twitter:
        recs.append(
            {
                "priority": "P2",
                "category": "entity_metadata",
                "issue": "Missing OpenGraph or Twitter Card metadata tags",
                "impact": "+5 GEO score",
                "fix": "Add og:title, og:description, og:image, and twitter:card meta tags in <head>.",
            }
        )

    # Multi-page deep audit when max_pages_per_site > 1
    audited_pages: List[Dict[str, Any]] = [
        {
            "url": final_url,
            "status": page_resp.status,
            "ttfbMs": page_resp.ttfb_ms,
            "title": title,
            "estimatedTokens": est_tokens,
            "markdown": clean_md if extract_markdown else None,
        }
    ]
    extra_pages_audited = 0
    if max_pages_per_site > 1:
        candidate_urls: List[str] = []
        seen_pages = {final_url.rstrip("/")}
        for u in sitemap_urls + [lnk["url"] for lnk in parser.links]:
            cu = u.split("#")[0].strip()
            if not cu.startswith(final_origin):
                continue
            if cu.rstrip("/") in seen_pages:
                continue
            if any(cu.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".svg", ".css", ".js", ".pdf", ".zip")):
                continue
            seen_pages.add(cu.rstrip("/"))
            candidate_urls.append(cu)
            if len(candidate_urls) >= (max_pages_per_site - 1):
                break

        for sub_url in candidate_urls:
            sub_resp = fetch(sub_url, timeout_secs, user_agent)
            if sub_resp.status == 200 and sub_resp.text:
                sub_p = PageContentParser(sub_resp.final_url or sub_url)
                sub_p.feed(sub_resp.text)
                sub_p.close()
                sub_vis = sub_p.get_visible_text()
                sub_md = sub_p.get_clean_markdown()
                audited_pages.append(
                    {
                        "url": sub_resp.final_url or sub_url,
                        "status": sub_resp.status,
                        "ttfbMs": sub_resp.ttfb_ms,
                        "title": re.sub(r"\s+", " ", sub_p.title).strip(),
                        "estimatedTokens": len(sub_vis) // 4,
                        "markdown": sub_md if extract_markdown else None,
                    }
                )
                extra_pages_audited += 1

    return {
        "url": final_url,
        "domain": domain,
        "auditedAt": audited_at,
        "success": True,
        "httpStatus": page_resp.status,
        "ttfbMs": page_resp.ttfb_ms,
        "overallScore": overall_score,
        "grade": grade,
        "subScores": {
            "aiCrawlerAccess": crawler_score,
            "llmsTxtReadiness": llms_score,
            "structuredData": schema_score,
            "citabilityAndSemantics": citability_score,
            "technicalSeo": tech_score,
            "entityMetadata": metadata_score,
        },
        "aiCrawlers": {
            "checked": check_ai_crawlers,
            "robotsTxtFound": robots_found,
            "robotsTxtUrl": robots_url,
            "xRobotsTag": x_robots_tag,
            "metaRobots": parser.meta_robots or None,
            "bots": robots_eval["bots"],
            "crawlDelays": robots_eval["crawlDelays"],
            "blockedCriticalAiSearchBots": robots_eval["blockedCriticalAiSearchBots"],
            "allowedBotCount": robots_eval["allowedBotCount"],
            "blockedBotCount": robots_eval["blockedBotCount"],
        },
        "llmsTxt": {
            "exists": llms_eval["exists"],
            "llmsFullExists": llms_eval["llmsFullExists"],
            "specCompliant": llms_eval["specCompliant"],
            "hasH1": llms_eval["hasH1"],
            "hasBlockquote": llms_eval["hasBlockquote"],
            "hasSections": llms_eval["hasSections"],
            "linkCount": llms_eval["linkCount"],
            "generatedDraftKey": None,
            "generatedDraftPreview": (llms_draft[:450] + ("..." if len(llms_draft) > 450 else "")) if llms_draft else None,
        },
        "llmsTxtDraft": llms_draft,
        "structuredData": {
            "jsonLdCount": schema_eval["jsonLdCount"],
            "invalidJsonLdCount": schema_eval["invalidJsonLdCount"],
            "detectedTypes": schema_eval["detectedTypes"],
            "missingRecommendedTypes": schema_eval["missingRecommendedTypes"],
            "hasOpenGraph": has_og,
            "hasTwitterCard": has_twitter,
            "recommendedJsonLdPatch": jsonld_patch,
        },
        "citability": {
            "isLikelyEmptySpa": is_likely_empty_spa,
            "rawHtmlBytes": raw_html_bytes,
            "visibleTextChars": visible_chars,
            "signalToNoiseRatio": snr,
            "estimatedTokens": est_tokens,
            "h1Count": h1_count,
            "h2Count": h2_count,
            "h3Count": h3_count,
            "hasFaqOrQaBlocks": has_faq_blocks,
            "hasTablesOrLists": parser.has_tables_or_lists,
            "numericFactsCount": numeric_facts,
        },
        "technicalSeo": {
            "httpsEnabled": https_enabled,
            "canonicalUrl": parser.canonical_url or None,
            "title": title,
            "titleLength": len(title),
            "metaDescriptionLength": len(description),
            "htmlLang": parser.html_lang or None,
            "sitemapFound": sitemap_found,
            "sitemapUrlCount": len(sitemap_urls),
        },
        "recommendations": recs,
        "extraPagesAudited": extra_pages_audited,
        "auditedPages": audited_pages,
    }


def main_cli(argv: Optional[List[str]] = None) -> int:
    """Standalone CLI runner for quick local audits without Apify SDK."""
    args = argv if argv is not None else sys.argv[1:]
    target = args[0] if args else "https://amakerc.github.io/agentguard-cli/"
    extract_md = "--markdown" in args
    result = audit_site(target, extract_markdown=extract_md, generate_llms_txt=True)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main_cli())
