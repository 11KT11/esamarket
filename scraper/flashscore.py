"""
esamarket FlashScore Scraper v4
"""

import asyncio
import json
from datetime import datetime
from playwright.async_api import async_playwright

FLASHSCORE_BASE = "https://www.flashscore.pl"
LEGIA_URL = FLASHSCORE_BASE + "/druzyna/legia-warszawa/K6kUepBs"

# Different hash fragments FlashScore might use for player stats tab
STATS_HASHES = [
    "/statystyki-zawodnikow",
    "/zestawienie-graczy",
    "/player-statistics",
    "/statystyki-zawodnikow/oceny",
]


async def get_last_match_urls(page, team_url, count=2):
    await page.goto(team_url + "/wyniki/", wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(3000)
    match_links = await page.eval_on_selector_all(
        'a[href*="/mecz/"]',
        'els => els.map(e => e.href).filter(h => h.includes("/mecz/"))'
    )
    seen = set()
    unique = []
    for link in match_links:
        clean = link.split("#")[0].split("?")[0].rstrip("/")
        if clean not in seen and "/mecz/" in clean:
            seen.add(clean)
            unique.append(clean)
            if len(unique) >= count:
                break
    return unique


async def try_find_ratings(page):
    """Try to extract player ratings from current page state."""
    return await page.evaluate('''() => {
        const results = [];
        const body = document.body.innerText;

        // Strategy: find all elements that look like ratings (X.X format between 1-10)
        const allEls = document.querySelectorAll('span, div, td');
        const ratingPattern = /^[1-9]\.[0-9]$/;

        for (const el of allEls) {
            if (el.children.length > 2) continue;
            const text = el.textContent.trim().replace(",", ".");
            if (!ratingPattern.test(text)) continue;

            const rating = parseFloat(text);
            if (rating < 1 || rating > 10) continue;

            // Walk up to find player name nearby
            let parent = el.parentElement;
            for (let i = 0; i < 6; i++) {
                if (!parent) break;
                const links = parent.querySelectorAll('a');
                for (const link of links) {
                    const name = link.textContent.trim();
                    if (name.length > 2 && name.length < 40 && !ratingPattern.test(name) && /[a-zA-Z]/.test(name)) {
                        const href = link.getAttribute("href") || "";
                        if (href.includes("zawodnik") || href.includes("player") || href.includes("hrac") || name.includes(" ") || name.includes(".")) {
                            results.push({name: name, rating: rating, goals: 0, assists: 0});
                            break;
                        }
                    }
                }
                if (results.length > 0 && results[results.length - 1].rating === rating) break;
                parent = parent.parentElement;
            }
        }

        // Deduplicate
        const seen = new Set();
        return results.filter(p => {
            if (seen.has(p.name)) return false;
            seen.add(p.name);
            return true;
        });
    }''')


async def scrape_match_ratings(page, match_url):
    players = []

    # Try each possible hash for player stats
    for hash_frag in STATS_HASHES:
        url = match_url + "/#" + hash_frag
        print("[scraper] Trying: " + url)
        await page.goto(url, wait_until="networkidle", timeout=30000)
        await page.wait_for_timeout(4000)

        players = await try_find_ratings(page)
        if players:
            print("[scraper] Found ratings with hash: " + hash_frag)
            break

    # If no hash worked, try clicking tabs on the base page
    if not players:
        print("[scraper] No hash worked, trying tab clicks...")
        await page.goto(match_url, wait_until="networkidle", timeout=30000)
        await page.wait_for_timeout(3000)

        # Find and click all tabs to see which one has ratings
        tab_texts = await page.evaluate('''() => {
            const tabs = document.querySelectorAll('a, button, div[role="tab"], li');
            const texts = [];
            for (const t of tabs) {
                const text = t.textContent.trim();
                if (text.length > 3 && text.length < 40) {
                    texts.push(text);
                }
            }
            return texts.filter(t => t.includes("STATYST") || t.includes("ZAWOD") || t.includes("PLAYER") || t.includes("RATING") || t.includes("OCEN"));
        }''')
        print("[scraper] Found relevant tabs: " + str(tab_texts))

        for tab_text in tab_texts:
            try:
                tab = page.get_by_text(tab_text, exact=True)
                if await tab.count() > 0:
                    await tab.first.click()
                    print("[scraper] Clicked tab: " + tab_text)
                    await page.wait_for_timeout(4000)

                    players = await try_find_ratings(page)
                    if players:
                        print("[scraper] Found ratings after clicking: " + tab_text)
                        break
            except Exception as e:
                print("[scraper] Click failed for: " + tab_text + " - " + str(e))

    # Debug: screenshot + page dump
    try:
        await page.screenshot(path="data/debug_match.png", full_page=True)
    except Exception:
        pass

    if not players:
        # Dump lines that contain numbers to help debug
        lines = await page.evaluate('''() => {
            return document.body.innerText.split("\\n")
                .map(l => l.trim())
                .filter(l => l.length > 3 && l.length < 100)
                .filter(l => /\\d\\.\\d/.test(l))
                .slice(0, 30);
        }''')
        print("[scraper] Lines containing X.X patterns:")
        for line in lines:
            print("[scraper]   > " + line)

    # Extract match info
    match_info = await page.evaluate('''() => {
        const info = {};
        const parts = document.title.split(" - ");
        if (parts.length >= 2) {
            info.home_team = parts[0].trim().split("(")[0].trim();
        }
        const scores = document.querySelectorAll('.detailScore__wrapper span, [class*="detailScore"] span');
        if (scores.length >= 2) {
            info.home_score = parseInt(scores[0].textContent.trim()) || 0;
            info.away_score = parseInt(scores[1].textContent.trim()) || 0;
        }
        const away = document.querySelector('.duelParticipant__away, [class*="away"] [class*="participant"]');
        info.away_team = away ? away.textContent.trim() : "Unknown";
        const home = document.querySelector('.duelParticipant__home, [class*="home"] [class*="participant"]');
        if (home) info.home_team = home.textContent.trim();
        return info;
    }''')

    if players:
        for p in players:
            print("[scraper]   FOUND: " + p["name"] + " = " + str(p["rating"]))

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
        print("[scraper] Finding last " + str(match_count) + " Legia matches...")
        match_urls = await get_last_match_urls(page, LEGIA_URL, count=match_count)
        print("[scraper] Found " + str(len(match_urls)) + " match URLs")
        results = []
        for url in match_urls:
            print("[scraper] === SCRAPING: " + url)
            try:
                match_data = await scrape_match_ratings(page, url)
                ht = match_data["home_team"]
                hs = str(match_data["home_score"])
                aws = str(match_data["away_score"])
                at = match_data["away_team"]
                pc = str(len(match_data["players"]))
                print("[scraper]   RESULT: " + ht + " " + hs + ":" + aws + " " + at)
                print("[scraper]   PLAYERS WITH RATINGS: " + pc)
                results.append(match_data)
            except Exception as e:
                print("[scraper]   ERROR: " + str(e))
        await browser.close()
    return results


if __name__ == "__main__":
    matches = asyncio.run(scrape_legia_last_matches(2))
    print(json.dumps(matches, indent=2, ensure_ascii=False))
