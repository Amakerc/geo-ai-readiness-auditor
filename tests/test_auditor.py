"""Unit test suite for GEO & AI Search Readiness Auditor (stdlib unittest only)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Dict

# Ensure products/geo-ai-readiness-auditor is importable when discovered from workspace root
ACTOR_ROOT = Path(__file__).resolve().parent.parent
if str(ACTOR_ROOT) not in sys.path:
    sys.path.insert(0, str(ACTOR_ROOT))

from src.auditor import (  # noqa: E402
    AI_CRAWLERS,
    FetchResponse,
    audit_site,
    evaluate_json_ld,
    evaluate_llms_txt,
    generate_llms_txt_draft,
    parse_robots_txt,
)
from src.main import _extract_input_urls  # noqa: E402


def _resp(
    url: str,
    status: int = 200,
    text: str = "",
    content_type: str = "text/html; charset=utf-8",
    extra_headers: Dict[str, str] | None = None,
    error: str | None = None,
    ttfb_ms: int = 120,
) -> FetchResponse:
    headers = {"content-type": content_type}
    if extra_headers:
        headers.update({k.lower(): v for k, v in extra_headers.items()})
    return FetchResponse(
        url=url,
        final_url=url,
        status=status,
        headers=headers,
        text=text,
        raw_bytes=len(text.encode("utf-8")),
        ttfb_ms=ttfb_ms,
        error=error,
    )


class TestGeoAuditor(unittest.TestCase):
    def test_robots_txt_12_ai_crawlers_matrix(self) -> None:
        robots = """
        # Global rules
        User-agent: *
        Allow: /
        Disallow: /admin/
        Sitemap: https://example.com/sitemap.xml

        User-agent: GPTBot
        Disallow: /

        User-agent: ClaudeBot
        Disallow: /
        Allow: /docs/
        Crawl-delay: 2

        User-agent: CCBot
        Disallow: /
        """
        res = parse_robots_txt(robots, path="/")
        self.assertEqual(set(res["bots"].keys()), set(AI_CRAWLERS))
        self.assertEqual(len(res["bots"]), 12)
        self.assertEqual(res["bots"]["GPTBot"], "blocked")
        self.assertEqual(res["bots"]["ClaudeBot"], "blocked")
        self.assertEqual(res["bots"]["CCBot"], "blocked")
        self.assertEqual(res["bots"]["PerplexityBot"], "allowed")
        self.assertEqual(res["bots"]["OAI-SearchBot"], "allowed")
        self.assertEqual(res["crawlDelays"].get("ClaudeBot"), 2.0)
        self.assertEqual(res["sitemaps"], ["https://example.com/sitemap.xml"])
        self.assertIn("GPTBot", res["blockedCriticalAiSearchBots"])
        self.assertIn("ClaudeBot", res["blockedCriticalAiSearchBots"])
        self.assertNotIn("CCBot", res["blockedCriticalAiSearchBots"])

        # Longest-match Allow wins on /docs/guide for ClaudeBot
        docs_res = parse_robots_txt(robots, path="/docs/guide")
        self.assertEqual(docs_res["bots"]["ClaudeBot"], "allowed")

    def test_llms_txt_detection_spec_and_soft_404_rejection(self) -> None:
        valid_llms = _resp(
            "https://good.dev/llms.txt",
            200,
            "# Good Dev\n\n> Fast AI developer toolkit.\n\n## Docs\n- [Guide](https://good.dev/docs)\n",
            content_type="text/plain; charset=utf-8",
        )
        valid_full = _resp(
            "https://good.dev/llms-full.txt",
            200,
            "# Good Dev Full\n\n> Complete documentation dump for LLMs.\n",
            content_type="text/markdown",
        )
        ev = evaluate_llms_txt(valid_llms, valid_full)
        self.assertTrue(ev["exists"])
        self.assertTrue(ev["llmsFullExists"])
        self.assertTrue(ev["specCompliant"])
        self.assertEqual(ev["score"], 100)

        # Soft-404 HTML page returned with HTTP 200 must NOT count as llms.txt
        soft_404 = _resp(
            "https://spa.dev/llms.txt",
            200,
            "<!DOCTYPE html><html><body><div id='root'></div></body></html>",
            content_type="text/html",
        )
        missing = _resp("https://spa.dev/llms-full.txt", 404, "")
        ev_bad = evaluate_llms_txt(soft_404, missing)
        self.assertFalse(ev_bad["exists"])
        self.assertFalse(ev_bad["specCompliant"])
        self.assertEqual(ev_bad["score"], 0)

    def test_json_ld_parsing_graph_and_invalid(self) -> None:
        blocks = [
            json.dumps(
                {
                    "@context": "https://schema.org",
                    "@graph": [
                        {"@type": "Organization", "name": "Acme"},
                        {"@type": ["SoftwareApplication", "Product"], "name": "Acme CLI"},
                    ],
                }
            ),
            "{ invalid json",
        ]
        ev = evaluate_json_ld(blocks)
        self.assertEqual(ev["jsonLdCount"], 1)
        self.assertEqual(ev["invalidJsonLdCount"], 1)
        self.assertIn("Organization", ev["detectedTypes"])
        self.assertIn("SoftwareApplication", ev["detectedTypes"])
        self.assertIn("Product", ev["detectedTypes"])
        self.assertIn("FAQPage", ev["missingRecommendedTypes"])

    def test_empty_spa_shell_detection(self) -> None:
        spa_html = (
            "<!DOCTYPE html><html lang='en'><head><title>App</title></head>"
            "<body><noscript>You need to enable JavaScript to run this app.</noscript>"
            "<div id='root'></div>"
            + ("<script>/* bundle */</script>" * 120)
            + "</body></html>"
        )

        def fake_fetch(url: str, timeout: int, ua: str) -> FetchResponse:
            if url.endswith("/robots.txt"):
                return _resp(url, 200, "User-agent: *\nAllow: /\n", "text/plain")
            if url.endswith("/llms.txt") or url.endswith("/llms-full.txt") or url.endswith("/sitemap.xml"):
                return _resp(url, 404, "")
            return _resp(url, 200, spa_html)

        res = audit_site("https://spa-only.example", fetcher=fake_fetch)
        self.assertTrue(res["success"])
        self.assertTrue(res["citability"]["isLikelyEmptySpa"])
        self.assertLessEqual(res["subScores"]["citabilityAndSemantics"], 25)
        issues = [r["category"] for r in res["recommendations"]]
        self.assertIn("citability", issues)
        self.assertIn("llms_txt", issues)

    def test_full_site_audit_high_score_and_clean_markdown(self) -> None:
        rich_html = """<!DOCTYPE html>
        <html lang="en">
        <head>
          <title>Acme AI Platform — Fast Developer Workflows</title>
          <meta name="description" content="Acme AI Platform helps engineering teams automate MCP security audits, monitor LLM spend, and ship 10x faster." />
          <link rel="canonical" href="https://acme.dev/" />
          <meta property="og:title" content="Acme AI Platform" />
          <meta property="og:description" content="Automate MCP audits and LLM cost control." />
          <meta property="og:image" content="https://acme.dev/og.png" />
          <meta name="twitter:card" content="summary_large_image" />
          <script type="application/ld+json">
            {"@context":"https://schema.org","@graph":[
              {"@type":"Organization","name":"Acme"},
              {"@type":"WebSite","name":"Acme"},
              {"@type":"FAQPage","mainEntity":[]}
            ]}
          </script>
        </head>
        <body>
          <nav><a href="/docs">Docs</a><a href="/pricing">Pricing</a></nav>
          <main>
            <h1>Acme AI Platform</h1>
            <p>Acme cuts AI engineering waste by 65% and verifies 12+ crawler rules in under 200ms with 99.9% uptime across 500+ teams.</p>
            <h2>Core Capabilities</h2>
            <ul>
              <li>Automated GEO &amp; AEO scoring from 0 to 100</li>
              <li>Real-time robots.txt verification for GPTBot, ClaudeBot, and PerplexityBot</li>
              <li>Instant llms.txt and Schema.org JSON-LD generation for rapid indexing</li>
            </ul>
            <h2>How does Acme work?</h2>
            <p>Simply pass your domain URLs via API or MCP. Acme inspects raw HTML, structured data, sitemaps, and crawler directives without spinning up heavy browsers, saving over 90% in compute costs while returning clean Markdown.</p>
          </main>
          <footer>Copyright 2026 Acme</footer>
        </body>
        </html>"""

        routes = {
            "https://acme.dev/": _resp("https://acme.dev/", 200, rich_html),
            "https://acme.dev/robots.txt": _resp(
                "https://acme.dev/robots.txt",
                200,
                "User-agent: *\nAllow: /\nSitemap: https://acme.dev/sitemap.xml\n",
                "text/plain",
            ),
            "https://acme.dev/llms.txt": _resp(
                "https://acme.dev/llms.txt",
                200,
                "# Acme AI Platform\n\n> Fast developer workflows.\n\n## Docs\n- [Docs](https://acme.dev/docs)\n",
                "text/plain",
            ),
            "https://acme.dev/llms-full.txt": _resp(
                "https://acme.dev/llms-full.txt",
                200,
                "# Acme Full Documentation\n\n> Full technical reference.\n",
                "text/plain",
            ),
            "https://acme.dev/sitemap.xml": _resp(
                "https://acme.dev/sitemap.xml",
                200,
                "<urlset><url><loc>https://acme.dev/</loc></url><url><loc>https://acme.dev/docs</loc></url></urlset>",
                "application/xml",
            ),
            "https://acme.dev/docs": _resp(
                "https://acme.dev/docs",
                200,
                "<html><head><title>Acme Docs</title></head><body><h1>Docs</h1><p>API reference guide.</p></body></html>",
            ),
        }

        def fake_fetch(url: str, timeout: int, ua: str) -> FetchResponse:
            return routes.get(url, _resp(url, 404, ""))

        res = audit_site(
            "https://acme.dev",
            max_pages_per_site=2,
            generate_llms_txt=True,
            extract_markdown=True,
            fetcher=fake_fetch,
        )
        self.assertTrue(res["success"])
        self.assertGreaterEqual(res["overallScore"], 90)
        self.assertEqual(res["grade"], "A")
        self.assertEqual(res["extraPagesAudited"], 1)
        self.assertEqual(len(res["auditedPages"]), 2)
        self.assertIn("# Acme AI Platform", res["auditedPages"][0]["markdown"])
        self.assertNotIn("Copyright 2026 Acme", res["auditedPages"][0]["markdown"])
        self.assertIn("# Acme AI Platform", res["llmsTxtDraft"])

    def test_unreachable_site_graceful_degradation(self) -> None:
        def failing_fetch(url: str, timeout: int, ua: str) -> FetchResponse:
            return _resp(url, status=0, text="", error="TimeoutError: timed out")

        res = audit_site("https://down.example", fetcher=failing_fetch)
        self.assertFalse(res["success"])
        self.assertEqual(res["httpStatus"], 0)
        self.assertEqual(res["overallScore"], 0)
        self.assertEqual(res["grade"], "F")
        self.assertIn("TimeoutError", res["errorReason"])

    def test_llms_draft_generator_and_input_extraction(self) -> None:
        draft = generate_llms_txt_draft(
            url="https://demo.io/",
            domain="demo.io",
            title="Demo Tool | Fast AI",
            description="Zero-dependency developer CLI.",
            links=[{"url": "https://demo.io/pricing", "text": "Pricing"}],
            sitemap_urls=["https://demo.io/docs"],
            headings_h2=["Features", "Pricing"],
        )
        self.assertTrue(draft.startswith("# Demo Tool"))
        self.assertIn("> Zero-dependency developer CLI.", draft)
        self.assertIn("https://demo.io/pricing", draft)

        urls = _extract_input_urls(
            {
                "urls": ["example.com", "https://example.com/"],
                "startUrls": [{"url": "https://polar.sh"}],
            }
        )
        self.assertEqual(urls, ["https://example.com/", "https://polar.sh/"])


if __name__ == "__main__":
    unittest.main()
