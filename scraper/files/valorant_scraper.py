"""
Valorant Match Data Scraper — vlr.gg
=====================================
Scrapes publicly available pro Valorant match data from vlr.gg.

Features:
  - Scrape match results from the results page (with pagination)
  - Scrape detailed match stats (map scores, player stats per map)
  - Export to CSV or JSON
  - Respectful rate limiting & retry logic

Usage:
  python valorant_scraper.py results --pages 3 --output matches.csv
  python valorant_scraper.py match --id 12345 --output match_detail.json
  python valorant_scraper.py results --pages 5 --detailed --output full_data.json

Requirements:
  pip install requests beautifulsoup4 pandas lxml
"""

import argparse
import csv
import json
import logging
import random
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import pandas as pd
import requests
from bs4 import BeautifulSoup

# ── Config ──────────────────────────────────────────────────────────────────

BASE_URL = "https://www.vlr.gg"
RESULTS_URL = f"{BASE_URL}/matches/results"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# Delay between requests (seconds) — be respectful
MIN_DELAY = 1.5
MAX_DELAY = 3.0

MAX_RETRIES = 3

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("valorant_scraper")


# ── Data Models ─────────────────────────────────────────────────────────────


@dataclass
class MatchSummary:
    """A single match result from the results listing page."""
    match_id: str
    match_url: str
    team1: str
    team2: str
    score1: str
    score2: str
    event: str
    timestamp: str  # raw text like "2h ago", "Jan 15"
    status: str     # "completed", etc.


@dataclass
class PlayerStat:
    """Per-map player stats from a match detail page."""
    player: str
    team: str
    agent: str
    acs: str        # average combat score
    kills: str
    deaths: str
    assists: str
    kd_diff: str
    kast: str       # kill/assist/survive/trade %
    adr: str        # average damage per round
    hs_pct: str     # headshot %
    fk: str         # first kills
    fd: str         # first deaths
    fk_diff: str


@dataclass
class MapResult:
    """Score info for a single map within a match."""
    map_name: str
    team1_score: str
    team2_score: str
    players: list[PlayerStat] = field(default_factory=list)


@dataclass
class MatchDetail:
    """Full detail for a single match."""
    match_id: str
    match_url: str
    team1: str
    team2: str
    score1: str
    score2: str
    event: str
    date: str
    maps: list[MapResult] = field(default_factory=list)


# ── HTTP Helper ─────────────────────────────────────────────────────────────


def fetch_page(url: str, params: dict | None = None) -> BeautifulSoup:
    """Fetch a page with retries, backoff, and polite delays."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            delay = random.uniform(MIN_DELAY, MAX_DELAY)
            time.sleep(delay)
            log.info(f"GET {url} (attempt {attempt})")
            resp = requests.get(url, headers=HEADERS, params=params, timeout=15)
            resp.raise_for_status()
            return BeautifulSoup(resp.text, "lxml")
        except requests.RequestException as e:
            log.warning(f"Request failed: {e}")
            if attempt == MAX_RETRIES:
                raise
            backoff = 2 ** attempt + random.random()
            log.info(f"Retrying in {backoff:.1f}s...")
            time.sleep(backoff)


# ── Scraper: Results Page ───────────────────────────────────────────────────


def scrape_results_page(page: int = 1) -> list[MatchSummary]:
    """Scrape a single page of match results from vlr.gg/matches/results."""
    soup = fetch_page(RESULTS_URL, params={"page": page})
    matches = []

    # Each match card is an <a> inside a results container
    match_links = soup.select("a.match-item")
    if not match_links:
        # Fallback: try alternate selector (vlr.gg layout may vary)
        match_links = soup.select("a.wf-module-item.match-item")

    for card in match_links:
        try:
            href = card.get("href", "")
            match_id = href.strip("/").split("/")[0] if href else ""
            match_url = BASE_URL + href if href else ""

            # Team names
            teams = card.select(".match-item-vs-team-name .text-of")
            team1 = teams[0].text.strip() if len(teams) > 0 else ""
            team2 = teams[1].text.strip() if len(teams) > 1 else ""

            # Scores
            scores = card.select(".match-item-vs-team-score .js-spoiler")
            score1 = scores[0].text.strip() if len(scores) > 0 else ""
            score2 = scores[1].text.strip() if len(scores) > 1 else ""

            # Event name
            event_el = card.select_one(
                ".match-item-event-series, .match-item-event .text-of"
            )
            event = event_el.text.strip() if event_el else ""

            # Timestamp
            time_el = card.select_one(".match-item-date .moment-tz-convert")
            timestamp = time_el.text.strip() if time_el else ""

            matches.append(
                MatchSummary(
                    match_id=match_id,
                    match_url=match_url,
                    team1=team1,
                    team2=team2,
                    score1=score1,
                    score2=score2,
                    event=event,
                    timestamp=timestamp,
                    status="completed",
                )
            )
        except Exception as e:
            log.warning(f"Skipping a match card due to parse error: {e}")
            continue

    log.info(f"Page {page}: found {len(matches)} matches")
    return matches


def scrape_results(num_pages: int = 1) -> list[MatchSummary]:
    """Scrape multiple pages of match results."""
    all_matches = []
    for page in range(1, num_pages + 1):
        page_matches = scrape_results_page(page)
        all_matches.extend(page_matches)
        if not page_matches:
            log.info("No more results found, stopping pagination.")
            break
    log.info(f"Total matches scraped: {len(all_matches)}")
    return all_matches


# ── Scraper: Match Detail ───────────────────────────────────────────────────


def scrape_match_detail(match_id: str) -> MatchDetail:
    """Scrape full detail (maps + player stats) for a single match."""
    url = f"{BASE_URL}/{match_id}"
    soup = fetch_page(url)

    # Header: teams & overall score
    header = soup.select_one(".match-header-vs")
    teams = header.select(".wf-title-med") if header else []
    team1 = teams[0].text.strip() if len(teams) > 0 else ""
    team2 = teams[1].text.strip() if len(teams) > 1 else ""

    scores = header.select(".js-spoiler") if header else []
    score1 = scores[0].text.strip() if len(scores) > 0 else ""
    score2 = scores[1].text.strip() if len(scores) > 1 else ""

    # Event & date
    event_el = soup.select_one(".match-header-event div:first-child .text-of")
    event = event_el.text.strip() if event_el else ""

    date_el = soup.select_one(".match-header-date .moment-tz-convert")
    date_str = date_el.text.strip() if date_el else ""

    detail = MatchDetail(
        match_id=match_id,
        match_url=url,
        team1=team1,
        team2=team2,
        score1=score1,
        score2=score2,
        event=event,
        date=date_str,
    )

    # ── Maps ────────────────────────────────────────────────────────────
    # vlr.gg uses tabs for each map; stats tables are in .vm-stats-game divs
    map_tabs = soup.select(".vm-stats-gamesnav-item")
    stat_containers = soup.select(".vm-stats-game")

    for i, container in enumerate(stat_containers):
        # Skip the "All Maps" aggregate if present
        game_id = container.get("data-game-id", "")
        if game_id == "all":
            continue

        # Map name from the tab
        map_name = ""
        if i < len(map_tabs):
            map_name_el = map_tabs[i].select_one("div")
            map_name = map_name_el.text.strip() if map_name_el else f"Map {i}"

        # Map score
        map_scores = container.select(".score")
        t1_score = map_scores[0].text.strip() if len(map_scores) > 0 else ""
        t2_score = map_scores[1].text.strip() if len(map_scores) > 1 else ""

        map_result = MapResult(
            map_name=map_name,
            team1_score=t1_score,
            team2_score=t2_score,
        )

        # Player stats tables (one per team per map)
        tables = container.select("table.wf-table-inset")
        current_team = team1
        for t_idx, table in enumerate(tables):
            if t_idx == 1:
                current_team = team2

            rows = table.select("tbody tr")
            for row in rows:
                cells = row.select("td")
                if len(cells) < 13:
                    continue

                player_el = cells[0].select_one(".text-of")
                agent_el = cells[0].select_one("img")

                map_result.players.append(
                    PlayerStat(
                        player=player_el.text.strip() if player_el else "",
                        team=current_team,
                        agent=agent_el.get("title", "") if agent_el else "",
                        acs=cells[1].text.strip(),
                        kills=cells[2].text.strip(),
                        deaths=cells[3].text.strip(),
                        assists=cells[4].text.strip(),
                        kd_diff=cells[5].text.strip(),
                        kast=cells[6].text.strip(),
                        adr=cells[7].text.strip(),
                        hs_pct=cells[8].text.strip(),
                        fk=cells[9].text.strip(),
                        fd=cells[10].text.strip(),
                        fk_diff=cells[11].text.strip(),
                    )
                )

        detail.maps.append(map_result)

    log.info(f"Match {match_id}: {team1} vs {team2} — {len(detail.maps)} map(s) parsed")
    return detail


# ── Export Helpers ───────────────────────────────────────────────────────────


def export_summaries_csv(matches: list[MatchSummary], path: str):
    df = pd.DataFrame([asdict(m) for m in matches])
    df.to_csv(path, index=False)
    log.info(f"Exported {len(matches)} match summaries to {path}")


def export_summaries_json(matches: list[MatchSummary], path: str):
    data = [asdict(m) for m in matches]
    Path(path).write_text(json.dumps(data, indent=2))
    log.info(f"Exported {len(matches)} match summaries to {path}")


def export_detail_json(detail: MatchDetail, path: str):
    Path(path).write_text(json.dumps(asdict(detail), indent=2))
    log.info(f"Exported match detail to {path}")


def export_details_json(details: list[MatchDetail], path: str):
    data = [asdict(d) for d in details]
    Path(path).write_text(json.dumps(data, indent=2))
    log.info(f"Exported {len(details)} detailed matches to {path}")


def flatten_details_to_csv(details: list[MatchDetail], path: str):
    """Flatten match details into a per-player-per-map CSV."""
    rows = []
    for d in details:
        for m in d.maps:
            for p in m.players:
                rows.append(
                    {
                        "match_id": d.match_id,
                        "event": d.event,
                        "date": d.date,
                        "team1": d.team1,
                        "team2": d.team2,
                        "series_score": f"{d.score1}-{d.score2}",
                        "map": m.map_name,
                        "map_score": f"{m.team1_score}-{m.team2_score}",
                        **asdict(p),
                    }
                )
    df = pd.DataFrame(rows)
    df.to_csv(path, index=False)
    log.info(f"Exported {len(rows)} player-map rows to {path}")


# ── CLI ─────────────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="Scrape Valorant match data from vlr.gg"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # ── results command ──
    res_parser = subparsers.add_parser("results", help="Scrape match results listing")
    res_parser.add_argument(
        "--pages", type=int, default=1, help="Number of result pages to scrape"
    )
    res_parser.add_argument(
        "--detailed",
        action="store_true",
        help="Also scrape full detail for each match (slower)",
    )
    res_parser.add_argument(
        "--output", "-o", default="matches.csv", help="Output file (.csv or .json)"
    )

    # ── match command ──
    match_parser = subparsers.add_parser("match", help="Scrape a single match detail")
    match_parser.add_argument("--id", required=True, help="vlr.gg match ID (from URL)")
    match_parser.add_argument(
        "--output", "-o", default="match_detail.json", help="Output file (.json)"
    )

    args = parser.parse_args()

    if args.command == "results":
        summaries = scrape_results(args.pages)

        if args.detailed:
            details = []
            for s in summaries:
                if not s.match_id:
                    continue
                try:
                    detail = scrape_match_detail(s.match_id)
                    details.append(detail)
                except Exception as e:
                    log.warning(f"Failed to scrape match {s.match_id}: {e}")
                    continue

            if args.output.endswith(".json"):
                export_details_json(details, args.output)
            else:
                flatten_details_to_csv(details, args.output)
        else:
            if args.output.endswith(".json"):
                export_summaries_json(summaries, args.output)
            else:
                export_summaries_csv(summaries, args.output)

    elif args.command == "match":
        detail = scrape_match_detail(args.id)
        export_detail_json(detail, args.output)


if __name__ == "__main__":
    main()
