import asyncio
import json
from datetime import datetime
from playwright.async_api import async_playwright

FLASHSCORE_BASE = "https://www.flashscore.pl"
LEGIA_URL = f"{FLASHSCORE_BASE}/druzyna/legia-warszawa/8jOioFMl"


async def get_last_match_urls(page, team_url, count=2):
    await page.goto(f"{team_url}/wyniki/", wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(3000)
    match_links = await page.eval_on_selector_all(
        'a[href*="/mecz/"]',
        'els => els.map(e => e.href).filter(h => h.includes("/mecz/"))'
    )
    seen = set()
    unique = []
    for link in match_links:
        match_id = link.split("/mecz/")[1].split("/")[0] if "/mecz/" in link else None
        if match_id and match_id not in seen:
            seen.add(match_id)
            unique.append(link.split("#")[0])
            if len(unique) >= count:
                break
    return unique


async def scrape_match_ratings(page, match_url):
    ratings_url = match_url.rstrip("/") + "/#/zestawienie-graczy"
    await page.goto(ratings_url, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(4000)
    try:
        tab = page.locator('a:has-text("Oceny graczy"), a:has-text("Player ratings"), button:has-text("Oceny")')
        if await tab.count() > 0:
            await tab.first.click()
            await page.wait_for_timeout(2000)
    except Exception:
        pass

    match_info = await page.evaluate('''() => {
        const info = {};
        const home = document.querySelector('[class*="home"] [class*="participant"], .duelParticipant__home');
        const away = document.querySelector('[class*="away"] [class*="participant"], .duelParticipant__away');
        info.home_team = home ? home.textContent.trim() : "Unknown";
        info.away_team = away ? away.textContent.trim() : "Unknown";
        const scores = document.querySelectorAll('[class*="detailScore"] span, .detailScore__wrapper span');
        if (scores.length >= 2) {
            info.home_score = parseInt(scores[0].textContent.trim()) || 0;
            info.away_score = parseInt(scores[1].textContent.trim()) || 0;
        }
        return info;
    }''')

    players = await page.evaluate('''() => {
        const results = [];
        const rows = document.querySelectorAll(
            '[class*="lineupRow"], [class*="playerRating"], tr[class*="lineup"], ' +
            '[class*="smh__participantRow"], [class*="playerStatsTable"] tr'
        );
        for (const row of rows) {
            const nameEl = row.querySelector(
                '[class*="playerName"], [class*="participant__name"], a[class*="name"], .smh__playerName'
            );
            const ratingEl = row.querySelector(
                '[class*="rating"], [class*="playerRating__rating"], .smh__rating, [class*="ratingValue"]'
            );
            if (nameEl && ratingEl) {
                const name = nameEl.textContent.trim();
                const ratingText = ratingEl.textContent.trim().replace(",", ".");
                const rating = parseFloat(ratingText);
                if (name && !isNaN(rating) && rating >= 1 && rating <= 10) {
                    let goals = 0, assists = 0;
                    const icons = row.querySelectorAll('[class*="icon"], svg, [class*="event"]');
                    icons.forEach(icon => {
                        const cls = icon.className || "";
                        const title = icon.getAttribute("title") || "";
                        if (cls.includes("goal") || title.includes("Gol")) goals++;
                        if (cls.includes("assist") || title.includes("Asyst")) assists++;
                    });
                    results.push({name, rating, goals, assists});
                }
            }
        }
        return results;
    }''')

    try:
        sid = match_url.split("/mecz/")[1].split("/")[0] if "/mecz/" in match_url else "unknown"
        await page.screenshot(path=f"data/debug_{sid}.png", full_page=False)
    except Exception:
        pass

    return {
        "url": match_url,
        "home_team": match_info.get("home_team", "Unknown"),
        "away_team": match_info.get("away_team", "Unknown"),
        "home_score": match_info.get("home_score", 0),
        "away_score": match_info.get("away_score", 0),
        "players": players,
        "scraped_at": datetime.utcnow().isoformat(),
    }


async def scrape_legia_last_matches(match_count=2):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            viewport={"width": 1280, "height": 800},
            locale="pl-PL",
        )
        page = await context.new_page()
        print(f"[scraper] Finding last {match_count} Legia matches...")
        match_urls = await get_last_match_urls(page, LEGIA_URL, count=match_count)
        print(f"[scraper] Found {len(match_urls)} match URLs")
        results = []
        for url in match_urls:
            print(f"[scraper] Scraping: {url}")
            try:
                match_data = await scrape_match_ratings(page, url)
                print(f"[scraper]   {match_data['home_team']} {m
