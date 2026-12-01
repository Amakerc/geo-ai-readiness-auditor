"""Apify Actor async entrypoint with Pay-Per-Event (PPE) charging & KV Store export."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from typing import Any, Dict, List

from .auditor import DEFAULT_USER_AGENT, audit_site, normalize_url

try:
    from apify import Actor  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    Actor = None  # type: ignore[assignment]


def _extract_input_urls(actor_input: Dict[str, Any]) -> List[str]:
    urls: List[str] = []
    seen = set()

    def _add(raw: str) -> None:
        norm = normalize_url(raw)
        if norm and norm not in seen:
            seen.add(norm)
            urls.append(norm)

    for item in actor_input.get("urls") or []:
        if isinstance(item, str):
            _add(item)
        elif isinstance(item, dict) and item.get("url"):
            _add(str(item["url"]))

    for item in actor_input.get("startUrls") or []:
        if isinstance(item, str):
            _add(item)
        elif isinstance(item, dict) and item.get("url"):
            _add(str(item["url"]))

    if not urls:
        _add("https://apify.com")
        _add("https://polar.sh")
    return urls[:500]


def _safe_kv_key(domain: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\-]+", "-", domain.lower()).strip("-") or "site"
    return f"llms-{slug}.txt"


async def _safe_charge(event_name: str, count: int = 1) -> bool:
    """Charge PPE event cleanly; returns False only if user hit max charge limit."""
    if Actor is None or count <= 0:
        return True
    try:
        res = await Actor.charge(event_name=event_name, count=count)
        if getattr(res, "event_charge_limit_reached", False):
            Actor.log.warning(f"Charge limit reached while charging '{event_name}'. Stopping further work gracefully.")
            return False
    except Exception as exc:  # noqa: BLE001
        # Local non-PPE runs or older SDK test environments gracefully skip charging
        Actor.log.debug(f"PPE charge skipped for '{event_name}' in local/non-PPE mode: {exc}")
    return True


async def main() -> None:
    # Standalone fallback when `apify` package is not installed locally
    if Actor is None:
        target = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("GEO_AUDIT_URL", "https://amakerc.github.io/agentguard-cli/")
        res = audit_site(target, generate_llms_txt=True, extract_markdown=False)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    async with Actor:
        actor_input = await Actor.get_input() or {}
        urls = _extract_input_urls(actor_input)
        max_pages = max(1, min(50, int(actor_input.get("maxPagesPerSite", 1))))
        generate_llms = bool(actor_input.get("generateLlmsTxt", True))
        extract_md = bool(actor_input.get("extractMarkdown", actor_input.get("includeCleanMarkdown", False)))
        check_crawlers = bool(actor_input.get("checkAiCrawlers", True))
        timeout_secs = max(5, min(45, int(actor_input.get("timeoutSecs", actor_input.get("timeoutSeconds", 15)))))
        max_concurrency = max(1, min(20, int(actor_input.get("maxConcurrency", 5))))
        user_agent = str(actor_input.get("customUserAgent") or DEFAULT_USER_AGENT).strip() or DEFAULT_USER_AGENT

        Actor.log.info(
            f"Starting GEO & AI Search Readiness audit for {len(urls)} URL(s) "
            f"(maxPagesPerSite={max_pages}, generateLlmsTxt={generate_llms}, extractMarkdown={extract_md})"
        )

        sem = asyncio.Semaphore(max_concurrency)
        limit_reached = False

        async def _process_one(target_url: str) -> None:
            nonlocal limit_reached
            if limit_reached:
                return
            async with sem:
                if limit_reached:
                    return
                Actor.log.info(f"Auditing {target_url} ...")
                result = await asyncio.to_thread(
                    audit_site,
                    target_url,
                    max_pages_per_site=max_pages,
                    generate_llms_txt=generate_llms,
                    extract_markdown=extract_md,
                    check_ai_crawlers=check_crawlers,
                    timeout_secs=timeout_secs,
                    user_agent=user_agent,
                )

                # Honest PPE billing: never charge for failed/unreachable domains
                if result.get("success"):
                    if not await _safe_charge("site-geo-audit", 1):
                        limit_reached = True

                    extra_pages = int(result.get("extraPagesAudited", 0))
                    if extra_pages > 0 and not limit_reached:
                        if not await _safe_charge("page-deep-audit", extra_pages):
                            limit_reached = True

                    llms_draft = result.pop("llmsTxtDraft", None)
                    if generate_llms and llms_draft:
                        kv_key = _safe_kv_key(result.get("domain", "site"))
                        try:
                            await Actor.set_value(kv_key, llms_draft, content_type="text/plain; charset=utf-8")
                            if isinstance(result.get("llmsTxt"), dict):
                                result["llmsTxt"]["generatedDraftKey"] = kv_key
                        except Exception as exc:  # noqa: BLE001
                            Actor.log.warning(f"Failed to write {kv_key} to Key-Value Store: {exc}")
                        if not limit_reached:
                            if not await _safe_charge("llms-txt-generated", 1):
                                limit_reached = True
                else:
                    result.pop("llmsTxtDraft", None)
                    Actor.log.warning(
                        f"Skipped billing for unreachable URL {target_url}: {result.get('errorReason')}"
                    )

                await Actor.push_data(result)

        await asyncio.gather(*(_process_one(u) for u in urls))
        Actor.log.info("GEO & AI Search Readiness audit run completed.")
