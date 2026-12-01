# GEO & AI Search Readiness Auditor — SEO, `llms.txt` & AI Crawler Check

**Is your website visible to ChatGPT Search, Claude, Perplexity, and Google AI Overviews?**

**GEO & AI Search Readiness Auditor** is a blazing-fast, zero-browser Python Apify Actor that evaluates any website across **6 deterministic Generative Engine Optimization (GEO / AEO / Technical SEO) dimensions (0–100 score, A–F grade)**, audits **12 major AI crawlers** in `robots.txt`, detects client-side SPA empty-shell rendering traps, and automatically generates **ready-to-deploy `llms.txt` drafts, Schema.org JSON-LD patches, and clean RAG-ready Markdown**.

Built for **SEO agencies, SaaS growth teams, n8n/Make workflows, and AI coding agents via Apify MCP**.

---

## What This Actor Audits (6 Dimensions · 0–100 GEO Score)

| Dimension | Weight | What Gets Checked |
| :--- | :---: | :--- |
| **1. AI Crawler Access Matrix (`robots.txt`)** | **25%** | Parses `robots.txt` (RFC 9309 longest-match precedence), `X-Robots-Tag`, and `<meta name="robots">` for **12 AI crawlers**: `GPTBot`, `OAI-SearchBot`, `ChatGPT-User`, `ClaudeBot`, `Claude-Web`, `PerplexityBot`, `Google-Extended`, `Applebot-Extended`, `CCBot`, `Bytespider`, `Meta-ExternalAgent`, and `Amazonbot`. |
| **2. `/llms.txt` & `/llms-full.txt` Readiness** | **20%** | Checks HTTP 200 availability (rejecting HTML soft-404 SPA fallbacks) and validates [llmstxt.org](https://llmstxt.org) structure (`# H1`, `> blockquote`, `## sections`, Markdown links). |
| **3. Structured Data & Schema.org JSON-LD** | **20%** | Parses all `<script type="application/ld+json">` blocks (`@graph` & arrays), detects `Organization`, `WebSite`, `SoftwareApplication`, `Product`, `FAQPage`, `Article`, and flags malformed JSON-LD. |
| **4. AI Citability & Empty-SPA Risk** | **15%** | Detects client-side JavaScript empty-shell traps (`<div id="root"></div>`, `<noscript>` warnings), measures visible text vs. raw HTML signal-to-noise ratio, H1–H3 semantic hierarchy, FAQ/Q&A blocks, tables/lists, and numeric fact density. |
| **5. Core Technical SEO & Discoverability** | **10%** | Audits HTTPS, HTTP status, TTFB latency (ms), `<title>` & `<meta name="description">` lengths, Canonical URL, and XML `sitemap.xml` discovery. |
| **6. Entity Metadata & Machine Readability** | **10%** | Verifies OpenGraph (`og:title`, `og:description`, `og:image`), Twitter Card tags, `<html lang>`, and clean Markdown extractability. |

### Plus Auto-Generated Deployable Fixes
- **Ready-to-Deploy `llms.txt` Draft**: Saved directly to the Apify Key-Value Store (`llms-<domain>.txt`) with a preview in the Dataset.
- **Schema.org JSON-LD Fix Patch**: Tailored `recommendedJsonLdPatch` snippet ready to drop into `<head>`.
- **Clean RAG-Ready Markdown**: Optional navigation/script-stripped Markdown with estimated LLM token counts (`extractMarkdown: true`).
- **Prioritized Action Plan**: P0 / P1 / P2 `recommendations` ranked by GEO score impact.

---

## Transparent Pay-Per-Event (PPE) Pricing

No browser overhead, no residential proxies, and **honest billing** — failed or unreachable domains are **never charged**.

| Event (`event_name`) | Price (USD) | When Charged |
| :--- | :---: | :--- |
| `apify-actor-start` | **`$0.0001`** | Once per Actor startup |
| `site-geo-audit` | **`$0.04`** | Per successfully audited website (full 6-dimension GEO/AEO/SEO audit + 12 AI crawlers) |
| `llms-txt-generated` | **`$0.03`** | Optional: per site when `generateLlmsTxt: true` (generates `llms.txt` in KV Store + JSON-LD patch) |
| `page-deep-audit` | **`$0.01`** | Optional: per additional internal page audited when `maxPagesPerSite > 1` |

> **Example Cost:** Auditing **100 client domains** (homepage + 12 AI crawlers + JSON-LD + SPA check) costs only **$4.00** (`$0.04/site`), or **$7.00** including auto-generated deployable `llms.txt` drafts for every domain!

---

## Input Example

```json
{
  "urls": [
    "https://apify.com",
    "https://polar.sh"
  ],
  "maxPagesPerSite": 1,
  "generateLlmsTxt": true,
  "extractMarkdown": false,
  "checkAiCrawlers": true,
  "timeoutSecs": 15,
  "maxConcurrency": 5
}
```

*(Also supports standard Apify `startUrls: [{"url": "https://example.com"}]` format.)*

---

## Output Example (Dataset JSON)

```json
{
  "url": "https://example.com/",
  "domain": "example.com",
  "auditedAt": "2026-12-01T13:15:00Z",
  "success": true,
  "httpStatus": 200,
  "ttfbMs": 214,
  "overallScore": 74,
  "grade": "B",
  "subScores": {
    "aiCrawlerAccess": 100,
    "llmsTxtReadiness": 0,
    "structuredData": 75,
    "citabilityAndSemantics": 90,
    "technicalSeo": 95,
    "entityMetadata": 100
  },
  "aiCrawlers": {
    "checked": true,
    "robotsTxtFound": true,
    "blockedCriticalAiSearchBots": [],
    "bots": {
      "GPTBot": "allowed",
      "OAI-SearchBot": "allowed",
      "ChatGPT-User": "allowed",
      "ClaudeBot": "allowed",
      "Claude-Web": "allowed",
      "PerplexityBot": "allowed",
      "Google-Extended": "allowed",
      "Applebot-Extended": "allowed",
      "CCBot": "allowed",
      "Bytespider": "allowed",
      "Meta-ExternalAgent": "allowed",
      "Amazonbot": "allowed"
    }
  },
  "llmsTxt": {
    "exists": false,
    "llmsFullExists": false,
    "specCompliant": false,
    "generatedDraftKey": "llms-example-com.txt",
    "generatedDraftPreview": "# Example SaaS\n\n> Workflow automation platform..."
  },
  "structuredData": {
    "jsonLdCount": 1,
    "detectedTypes": ["Organization"],
    "missingRecommendedTypes": ["WebSite", "SoftwareApplication", "Product", "FAQPage", "Article"],
    "recommendedJsonLdPatch": {
      "@context": "https://schema.org",
      "@graph": [
        { "@type": "WebSite", "name": "Example SaaS", "url": "https://example.com" },
        { "@type": "SoftwareApplication", "name": "Example SaaS", "url": "https://example.com/" }
      ]
    }
  },
  "recommendations": [
    {
      "priority": "P0",
      "category": "llms_txt",
      "issue": "Missing /llms.txt root manifest",
      "impact": "+18 to +20 GEO score",
      "fix": "Publish the auto-generated llms.txt draft at https://example.com/llms.txt (following llmstxt.org)."
    }
  ]
}
```

---

## Use with AI Agents via Apify MCP (`mcp.apify.com`)

Connect this Actor directly to **Claude Code, Cursor, Windsurf, or ChatGPT** using Apify's hosted MCP server:

```json
{
  "mcpServers": {
    "apify-geo-auditor": {
      "url": "https://mcp.apify.com?actors=geo-ai-readiness-auditor",
      "headers": {
        "Authorization": "Bearer YOUR_APIFY_TOKEN"
      }
    }
  }
}
```

Then ask your AI agent:
> *"Run a GEO & AI search readiness audit on https://my-saas.com, check if GPTBot and PerplexityBot are blocked, and draft a ready-to-deploy llms.txt file."*

---

## Related Developer Tooling & Support

- **Auditing Git repositories for AI coding agents & MCP security?** Check out our open-core CLI **[AgentGuard CLI](https://amakerc.github.io/agentguard-cli/)** (secret leaks, MCP `npx -y` supply-chain checks, and runaway LLM loop guardrails).
- **Support, custom enterprise rules, or bug reports**: [haruka7533@gmail.com](mailto:haruka7533@gmail.com)
