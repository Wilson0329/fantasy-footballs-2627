#!/usr/bin/env python3
"""
Fantasy Footballs Cup — data builder (2026/27).
Reads league ID and cup GW schedule from Firestore (settings/site).
Outputs docs/cup_data.json.

Usage:
    python3 build_cup_data.py
    python3 build_cup_data.py --output path/to/cup_data.json
"""

import argparse
import json
import os
import time
from datetime import date

import requests

from fpl_firestore import init_firebase, load_site_settings, require_league_id, fetch_teams_from_fpl

BASE = "https://fantasy.premierleague.com/api"
CUP_NAME = "Fantasy Footballs Cup"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0", "Accept": "application/json"})

# ── Config: Firestore, or CLI overrides for local / off-season rebuilds ───────
_cli = argparse.ArgumentParser(add_help=False)
_cli.add_argument("--output", default="docs/cup_data.json")
_cli.add_argument("--league-id", type=int, default=None,
                  help="Use this league id directly and skip Firestore (for local/off-season rebuilds).")
_cli.add_argument("--season", default=None, help="Season label to stamp (used with --league-id).")
ARGS, _ = _cli.parse_known_args()

if ARGS.league_id:
    print(f"Using --league-id {ARGS.league_id} (skipping Firestore).")
    LEAGUE_ID = ARGS.league_id
    SEASON    = ARGS.season or "2026/27"
    TEAMS     = fetch_teams_from_fpl(LEAGUE_ID, SESSION)
else:
    print("Loading site settings from Firestore...")
    _db        = init_firebase()
    _settings  = load_site_settings(_db)
    LEAGUE_ID  = require_league_id(_settings)
    SEASON     = _settings.get("season", "2026/27")
    TEAMS      = fetch_teams_from_fpl(LEAGUE_ID, SESSION)
# ─────────────────────────────────────────────────────────────────────────────

# ── 2026/27 cup schedule (fixed format) ──────────────────────────────────────
# Round 1: two groups of six, round-robin — top 4 of each advance (8 teams).
# Round 2: the eight qualifiers are re-seeded into two groups of four, round-robin
#          — top 2 of each reach the semis (4 teams).
# Semis: two-legged. Final: single match.
SEEDING_GW     = 15                    # groups formed by the league table after GW15
GROUP_GWS      = [16, 18, 20, 22, 24]  # round 1 (5 rounds for 6 teams)
GROUP2_GWS     = [26, 28, 30]          # round 2 (3 rounds for 4 teams)
SEMI_GWS       = [34, 35]              # two-legged semi-finals
FINAL_GW       = 38                    # single-match final
GROUP1_ADVANCE = 4                     # top 4 of each group of six advance
GROUP2_ADVANCE = 2                     # top 2 of each group of four reach the semis

# The commissioner's announced seeding (CUPDATE after GW15), locked for the whole
# cup. Entry IDs in seed order: 1–6 = Group A, 7–12 = Group B. Never re-derive this
# from the table: Adam and George finished GW15 level on 759, and re-sorting each run
# let the tie flip with the live league order, swapping their seeds and fixtures.
OFFICIAL_SEEDING = [
    5171746,  # A1 Sam      Soucek Sadness
    8444994,  # A2 Charles  Silverware Foxes
    1552043,  # A3 Joe      Respect The CV
    7067293,  # A4 Ed       Kayode Ugly
    5291090,  # A5 Jason    Change Name
    3523822,  # A6 Alex     Pain in Dias
    6415977,  # B1 Adam     Call the Tzolis
    1442119,  # B2 George   GVG XI
    5194548,  # B3 Arun     Habibi Jeebies
    6815970,  # B4 Dom      Tonali-tarian
    153220,   # B5 Ant      Zabelta's Legacy
    3285103,  # B6 Dave     Super Park Rateta FC
]

# Stage-1 fixtures are drawn by the commissioner and announced one round at a time
# ("CUPDATE" posts), so only announced rounds are listed here. Pairs are positions
# within the group (1 = best-placed after GW15). A round that isn't listed shows as
# "to be announced". Add each new round here when it's posted.
#   Group A: 1 Sam, 2 Charles, 3 Joe, 4 Ed, 5 Jason, 6 Alex
#   Group B: 1 Adam, 2 George, 3 Arun, 4 Dom, 5 Ant, 6 Dave
ANNOUNCED_FIXTURES = {
    16: {"A": [(1, 6), (2, 5), (3, 4)],   # Sam v Alex | Charles v Jason | Joe v Ed
         "B": [(1, 6), (2, 5), (3, 4)]},  # Adam v Dave | George v Ant | Arun v Dom
    18: {"A": [(1, 5), (4, 6), (2, 3)],   # Sam v Jason | Ed v Alex | Charles v Joe
         "B": [(1, 5), (4, 6), (2, 3)]},  # Adam v Ant | Dom v Dave | George v Arun
    20: {"A": [(1, 4), (5, 3), (6, 2)],   # Sam v Ed | Jason v Joe | Alex v Charles
         "B": [(1, 4), (5, 3), (6, 2)]},  # Adam v Dom | Ant v Arun | Dave v George
    22: {"A": [(1, 3), (4, 2), (5, 6)],   # Sam v Joe | Ed v Charles | Jason v Alex
         "B": [(1, 3), (4, 2), (5, 6)]},  # Adam v Arun | Dom v George | Ant v Dave
    24: {"A": [(1, 2), (3, 6), (4, 5)],   # Sam v Charles | Joe v Alex | Ed v Jason
         "B": [(1, 2), (3, 6), (4, 5)]},  # Adam v George | Arun v Dave | Dom v Ant
}
# Round-robin fixture pattern for 4 teams (positions 1–4 within group)
GROUP4_ROUNDS = [
    [(1, 2), (3, 4)],
    [(1, 3), (2, 4)],
    [(1, 4), (2, 3)],
]


def fetch(path, retries=3):
    url = f"{BASE}{path}"
    for attempt in range(retries):
        try:
            resp = SESSION.get(url, timeout=15)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            if attempt == retries - 1:
                raise
            print(f"  Retry {attempt + 1} for {path}: {e}")
            time.sleep(1)


def current_gw(bootstrap):
    for event in bootstrap["events"]:
        if event["is_current"]:
            return event["id"]
    for event in reversed(bootstrap["events"]):
        if event.get("finished"):
            return event["id"]
    return 1


def gw_is_finished(bootstrap, gw):
    for event in bootstrap["events"]:
        if event["id"] == gw:
            return event["finished"]
    return False


# ─── Cup score calculation ────────────────────────────────────────────────────

def cup_score_from_picks(picks_data, live_elements, first_fixture_by_team, player_team):
    """
    Cup score = sum of playing XI raw points (no captain bonus).
    - Bench boost chip: only positions 1-11 count (chip effect nullified).
    - Auto-subs (no chip): bench player gets multiplier=1 → counted; displaced starter gets 0 → excluded.
    - DGW players: only their first-fixture points count.
    """
    score = 0
    captain_pts = 0
    vice_pts = 0
    bench_boost = picks_data.get("active_chip") == "bboost"

    for pick in picks_data["picks"]:
        if bench_boost:
            if pick["position"] > 11:
                continue
        else:
            if pick["multiplier"] == 0:
                continue
        pid = pick["element"]
        el = live_elements.get(pid, {})
        explain = el.get("explain", [])

        if len(explain) > 1:
            # DGW — only count points from the first fixture
            team_id = player_team.get(pid)
            first_fix_id = first_fixture_by_team.get(team_id)
            pts = 0
            for fix_explain in explain:
                if fix_explain.get("fixture") == first_fix_id:
                    pts = sum(s.get("points", 0) for s in fix_explain.get("stats", []))
                    break
        else:
            pts = el.get("stats", {}).get("total_points", 0)

        score += pts
        if pick["is_captain"]:
            captain_pts = pts
        if pick["is_vice_captain"]:
            vice_pts = pts

    return {"score": score, "captain_pts": captain_pts, "vice_pts": vice_pts}


def match_result(home_data, away_data):
    """Returns 'home', 'away', or 'draw'. Uses captain/vice as tiebreaker."""
    if home_data["score"] > away_data["score"]:
        return "home"
    if away_data["score"] > home_data["score"]:
        return "away"
    if home_data["captain_pts"] > away_data["captain_pts"]:
        return "home"
    if away_data["captain_pts"] > home_data["captain_pts"]:
        return "away"
    if home_data["vice_pts"] > away_data["vice_pts"]:
        return "home"
    if away_data["vice_pts"] > home_data["vice_pts"]:
        return "away"
    return "draw"


# ─── Seeding GW standings ─────────────────────────────────────────────────────

def get_seeding_points(entry_id):
    history = fetch(f"/entry/{entry_id}/history/")
    for gw in history["current"]:
        if gw["event"] == SEEDING_GW:
            return gw["total_points"]
    # Fall back to the latest available GW if seeding GW not yet played
    if history["current"]:
        return history["current"][-1]["total_points"]
    return 0


def build_seeding_standings():
    print(f"Fetching GW{SEEDING_GW} standings for all {len(TEAMS)} teams...")
    standings = []
    for team in TEAMS:
        pts = get_seeding_points(team["entry_id"])
        standings.append({**team, "seeding_points": pts})
        print(f"  {team['name']}: {pts} pts")
    ids = {t["entry_id"] for t in standings}
    if set(OFFICIAL_SEEDING) == ids:
        order = {eid: i for i, eid in enumerate(OFFICIAL_SEEDING)}
        standings.sort(key=lambda t: order[t["entry_id"]])
    else:
        # Only reachable if the league's teams change. Fall back to a stable order
        # (points, then entry ID) so a tie can never flip between runs.
        print(f"WARNING: OFFICIAL_SEEDING doesn't match the league's teams "
              f"(missing {sorted(ids - set(OFFICIAL_SEEDING))}, "
              f"extra {sorted(set(OFFICIAL_SEEDING) - ids)}); using points order.")
        standings.sort(key=lambda t: (-t["seeding_points"], t["entry_id"]))
    return standings


# ─── Live player points ───────────────────────────────────────────────────────

_live_cache = {}
_fixtures_cache = {}


def get_live_elements(gw):
    if gw not in _live_cache:
        print(f"  Fetching live data for GW{gw}...")
        data = fetch(f"/event/{gw}/live/")
        _live_cache[gw] = {el["id"]: el for el in data["elements"]}
    return _live_cache[gw]


def get_first_fixture_by_team(gw):
    if gw not in _fixtures_cache:
        fixtures = fetch(f"/fixtures/?event={gw}")
        fixtures_sorted = sorted(fixtures, key=lambda f: f.get("kickoff_time") or "")
        first = {}
        for fix in fixtures_sorted:
            for team_id in [fix["team_h"], fix["team_a"]]:
                if team_id not in first:
                    first[team_id] = fix["id"]
        _fixtures_cache[gw] = first
    return _fixtures_cache[gw]


# ─── Group stage ─────────────────────────────────────────────────────────────

def build_group(group_label, group_teams, bootstrap, rounds=None, gws=GROUP_GWS, advance=2):
    """rounds=None → use the commissioner's ANNOUNCED_FIXTURES for each gw (stage 1)."""
    print(f"\nBuilding Group {group_label} ({len(group_teams)} teams, top {advance} advance)...")

    ranked = {i + 1: group_teams[i] for i in range(len(group_teams))}

    fixtures = []
    records = {t["entry_id"]: {
        "entry_id": t["entry_id"], "name": t["name"], "manager": t["manager"],
        "played": 0, "won": 0, "drawn": 0, "lost": 0,
        "points_for": 0, "points_against": 0, "cup_points": 0,
    } for t in group_teams}

    h2h = {t["entry_id"]: {t2["entry_id"]: None for t2 in group_teams} for t in group_teams}

    for round_idx, gw in enumerate(gws):
        if rounds is not None:
            if round_idx >= len(rounds):
                break
            round_fixtures = rounds[round_idx]
        else:
            round_fixtures = ANNOUNCED_FIXTURES.get(gw, {}).get(group_label)
            if not round_fixtures:
                fixtures.append({"gw": gw, "label": f"Round {round_idx + 1}",
                                 "status": "tba", "matches": []})
                continue
        finished = gw_is_finished(bootstrap, gw)
        matches = []

        for (rank_a, rank_b) in round_fixtures:
            home_team = ranked.get(rank_a)
            away_team = ranked.get(rank_b)
            if not home_team or not away_team:
                continue

            if not finished:
                matches.append({
                    "home": {"entry_id": home_team["entry_id"], "name": home_team["name"], "score": None, "captain_pts": None, "vice_pts": None},
                    "away": {"entry_id": away_team["entry_id"], "name": away_team["name"], "score": None, "captain_pts": None, "vice_pts": None},
                    "result": None,
                    "status": "upcoming",
                })
                continue

            live = get_live_elements(gw)
            first_fix = get_first_fixture_by_team(gw)
            player_team = {p["id"]: p["team"] for p in bootstrap["elements"]}

            home_picks = fetch(f"/entry/{home_team['entry_id']}/event/{gw}/picks/")
            away_picks = fetch(f"/entry/{away_team['entry_id']}/event/{gw}/picks/")

            home_data = cup_score_from_picks(home_picks, live, first_fix, player_team)
            away_data = cup_score_from_picks(away_picks, live, first_fix, player_team)
            result = match_result(home_data, away_data)

            hid, aid = home_team["entry_id"], away_team["entry_id"]
            records[hid]["played"] += 1
            records[aid]["played"] += 1
            records[hid]["points_for"]     += home_data["score"]
            records[hid]["points_against"] += away_data["score"]
            records[aid]["points_for"]     += away_data["score"]
            records[aid]["points_against"] += home_data["score"]

            if result == "home":
                records[hid]["won"]        += 1
                records[hid]["cup_points"] += 2
                records[aid]["lost"]       += 1
                h2h[hid][aid] = "win";  h2h[aid][hid] = "loss"
            elif result == "away":
                records[aid]["won"]        += 1
                records[aid]["cup_points"] += 2
                records[hid]["lost"]       += 1
                h2h[hid][aid] = "loss"; h2h[aid][hid] = "win"
            else:
                records[hid]["drawn"]      += 1
                records[hid]["cup_points"] += 1
                records[aid]["drawn"]      += 1
                records[aid]["cup_points"] += 1
                h2h[hid][aid] = "draw"; h2h[aid][hid] = "draw"

            matches.append({
                "home": {"entry_id": hid, "name": home_team["name"],
                         "score": home_data["score"], "captain_pts": home_data["captain_pts"], "vice_pts": home_data["vice_pts"]},
                "away": {"entry_id": aid, "name": away_team["name"],
                         "score": away_data["score"], "captain_pts": away_data["captain_pts"], "vice_pts": away_data["vice_pts"]},
                "result": result,
                "status": "complete",
            })

        fixtures.append({
            "gw": gw,
            "label": f"Round {round_idx + 1}",
            "status": "complete" if finished else "upcoming",
            "matches": matches,
        })

    standings = build_standings(list(records.values()), h2h)
    for i, row in enumerate(standings):
        row["position"] = i + 1
        row["qualified"] = i < advance

    return {"teams": list(group_teams), "fixtures": fixtures, "standings": standings, "advance": advance}


def build_standings(records, h2h):
    """Group order: cup points, then ties settled head-to-head.

    Teams level on cup points are ranked on results between just those teams
    (a mini-table of H2H wins). Any that are still level go back through the
    same step among themselves, so e.g. in a four-way tie that splits 2-2-1-1,
    the two teams on 2 are decided by their own match. When H2H can't separate
    them — a loop where everyone beat someone, or a drawn match — total points
    scored in the group decides. Mirrored by sortCupStandings() in index.html.
    """
    def resolve(tied):
        if len(tied) <= 1:
            return list(tied)
        ids = [r["entry_id"] for r in tied]
        wins = {r["entry_id"]: sum(1 for o in ids if o != r["entry_id"] and h2h[r["entry_id"]].get(o) == "win")
                for r in tied}
        levels = sorted(set(wins.values()), reverse=True)
        if len(levels) == 1:   # H2H can't separate them (loop / draws): total points scored
            return sorted(tied, key=lambda r: -r["points_for"])
        out = []
        for w in levels:
            out.extend(resolve([r for r in tied if wins[r["entry_id"]] == w]))
        return out

    records.sort(key=lambda r: (-r["cup_points"], -r["points_for"]))
    result = []
    i = 0
    while i < len(records):
        j = i
        while j < len(records) and records[j]["cup_points"] == records[i]["cup_points"]:
            j += 1
        result.extend(resolve(records[i:j]))
        i = j
    return result


# ─── Second-round group stage (re-seed the 8 qualifiers) ──────────────────────

def build_second_round(group_a_standings, group_b_standings, bootstrap):
    """
    Take the top GROUP1_ADVANCE of each first-round group, re-seed the eight
    qualifiers into two fresh groups of four (snake draw), and play a round-robin.
    Top GROUP2_ADVANCE of each second-round group reach the semi-finals.
    """
    print("\nBuilding second-round groups...")
    qualifiers = [s for s in group_a_standings if s["qualified"]] + \
                 [s for s in group_b_standings if s["qualified"]]

    # Seed the qualifiers: better first-round finish first, then cup points, then
    # points for. Snake the eight seeds into two balanced groups of four:
    #   Group C: seeds 1, 4, 5, 8    Group D: seeds 2, 3, 6, 7
    seeds = sorted(qualifiers, key=lambda r: (r["position"], -r.get("cup_points", 0), -r.get("points_for", 0)))

    def team_of(s):
        return {"entry_id": s["entry_id"], "name": s["name"], "manager": s["manager"]}

    if len(seeds) >= 8:
        c_teams = [team_of(seeds[i]) for i in (0, 3, 4, 7)]
        d_teams = [team_of(seeds[i]) for i in (1, 2, 5, 6)]
    else:
        # Round 1 not finished yet — split whatever qualifiers we have so far.
        c_teams = [team_of(s) for s in seeds[0::2]]
        d_teams = [team_of(s) for s in seeds[1::2]]

    group_c = build_group("C", c_teams, bootstrap, rounds=GROUP4_ROUNDS, gws=GROUP2_GWS, advance=GROUP2_ADVANCE)
    group_d = build_group("D", d_teams, bootstrap, rounds=GROUP4_ROUNDS, gws=GROUP2_GWS, advance=GROUP2_ADVANCE)
    return {"C": group_c, "D": group_d}


# ─── Knockout ─────────────────────────────────────────────────────────────────

TBD = {"entry_id": None, "name": "TBD", "manager": ""}


def empty_knockout():
    """Semis and final with no teams yet (shown as 'to be decided')."""
    return {
        "semi_finals": [
            {"label": f"Semi-Final {i + 1}", "team_a": dict(TBD), "team_b": dict(TBD),
             "legs": [{"gw": gw, "score_a": None, "score_b": None, "status": "upcoming"} for gw in SEMI_GWS],
             "aggregate_a": 0, "aggregate_b": 0, "winner": None}
            for i in range(2)
        ],
        "final": {"gw": FINAL_GW, "team_a": dict(TBD), "team_b": dict(TBD),
                  "score_a": None, "score_b": None, "winner": None, "status": "upcoming"},
    }


def build_knockout(group_a_standings, group_b_standings, bootstrap):
    print("\nBuilding knockout stage...")

    qualifiers_a = [s for s in group_a_standings if s["qualified"]]
    qualifiers_b = [s for s in group_b_standings if s["qualified"]]

    semi_matchups = [
        (qualifiers_a[0], qualifiers_b[1]),
        (qualifiers_a[1], qualifiers_b[0]),
    ]

    semi_finals = []
    final_teams = []

    for idx, (team_a, team_b) in enumerate(semi_matchups):
        legs = []
        agg_a, agg_b = 0, 0
        # Level on aggregate: captain points across both legs, then vice-captain
        # (the cup's single-match tiebreak applied to the tie). Assumption — the
        # rules don't spell out a semi-final tiebreak.
        tb_a = {"score": 0, "captain_pts": 0, "vice_pts": 0}
        tb_b = {"score": 0, "captain_pts": 0, "vice_pts": 0}

        for gw in SEMI_GWS:
            if not gw_is_finished(bootstrap, gw):
                legs.append({"gw": gw, "score_a": None, "score_b": None, "status": "upcoming"})
                continue

            live = get_live_elements(gw)
            first_fix = get_first_fixture_by_team(gw)
            player_team = {p["id"]: p["team"] for p in bootstrap["elements"]}
            picks_a = fetch(f"/entry/{team_a['entry_id']}/event/{gw}/picks/")
            picks_b = fetch(f"/entry/{team_b['entry_id']}/event/{gw}/picks/")
            data_a = cup_score_from_picks(picks_a, live, first_fix, player_team)
            data_b = cup_score_from_picks(picks_b, live, first_fix, player_team)
            agg_a += data_a["score"]
            agg_b += data_b["score"]
            for k in tb_a:
                tb_a[k] += data_a[k]
                tb_b[k] += data_b[k]
            legs.append({
                "gw": gw,
                "score_a": data_a["score"],
                "score_b": data_b["score"],
                "status": "complete",
            })

        all_played = all(l["status"] == "complete" for l in legs)
        winner = None
        if all_played:
            res = match_result(tb_a, tb_b)
            if res == "home":
                winner = {"entry_id": team_a["entry_id"], "name": team_a["name"], "manager": team_a["manager"]}
            elif res == "away":
                winner = {"entry_id": team_b["entry_id"], "name": team_b["name"], "manager": team_b["manager"]}
            final_teams.append(winner or {"entry_id": None, "name": "TBD", "manager": ""})
        else:
            final_teams.append({"entry_id": None, "name": "TBD", "manager": ""})

        semi_finals.append({
            "label": f"Semi-Final {idx + 1}",
            "team_a": {"entry_id": team_a["entry_id"], "name": team_a["name"], "manager": team_a["manager"]},
            "team_b": {"entry_id": team_b["entry_id"], "name": team_b["name"], "manager": team_b["manager"]},
            "legs": legs,
            "aggregate_a": agg_a,
            "aggregate_b": agg_b,
            "winner": winner,
        })

    final_team_a = final_teams[0] if len(final_teams) > 0 else {"entry_id": None, "name": "TBD", "manager": ""}
    final_team_b = final_teams[1] if len(final_teams) > 1 else {"entry_id": None, "name": "TBD", "manager": ""}
    final_finished = gw_is_finished(bootstrap, FINAL_GW)
    final_score_a, final_score_b, final_winner = None, None, None

    if final_finished and final_team_a["entry_id"] and final_team_b["entry_id"]:
        live = get_live_elements(FINAL_GW)
        first_fix = get_first_fixture_by_team(FINAL_GW)
        player_team = {p["id"]: p["team"] for p in bootstrap["elements"]}
        picks_a = fetch(f"/entry/{final_team_a['entry_id']}/event/{FINAL_GW}/picks/")
        picks_b = fetch(f"/entry/{final_team_b['entry_id']}/event/{FINAL_GW}/picks/")
        data_a = cup_score_from_picks(picks_a, live, first_fix, player_team)
        data_b = cup_score_from_picks(picks_b, live, first_fix, player_team)
        final_score_a = data_a["score"]
        final_score_b = data_b["score"]
        # Level scores: captain points decide, then vice-captain (cup rules).
        res = match_result(data_a, data_b)
        if res == "home":
            final_winner = final_team_a
        elif res == "away":
            final_winner = final_team_b

    return {
        "semi_finals": semi_finals,
        "final": {
            "gw": FINAL_GW,
            "team_a": final_team_a,
            "team_b": final_team_b,
            "score_a": final_score_a,
            "score_b": final_score_b,
            "winner": final_winner,
            "status": "complete" if final_finished else "upcoming",
        },
    }


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    args = ARGS

    print("Fetching bootstrap data...")
    bootstrap = fetch("/bootstrap-static/")
    cur_gw = current_gw(bootstrap)
    print(f"Current GW: {cur_gw}")
    print(f"Cup schedule — Group: {GROUP_GWS}, Semis: {SEMI_GWS}, Final: GW{FINAL_GW}")

    # Seeding GW standings → split into groups
    seeding = build_seeding_standings()
    print(f"\nGW{SEEDING_GW} standings (determines groups):")
    for i, t in enumerate(seeding):
        group = "A" if i < 6 else "B"
        print(f"  {i+1}. [{group}] {t['name']} — {t['seeding_points']} pts")

    # The groups are only seeded once GW15 is played. Until then, don't publish a
    # speculative bracket (it would shuffle every week) — write a pre-seed
    # placeholder so the site shows the format & schedule, and only flip to the
    # live bracket once real seeding exists.
    if not seeding or not gw_is_finished(bootstrap, SEEDING_GW):
        print(f"\nGW{SEEDING_GW} not finished yet — cup not seeded. Writing pre-seed "
              f"placeholder (site shows the format & schedule until then).")
        placeholder = {
            "metadata": {
                "cup_name":     CUP_NAME,
                "league_id":    LEAGUE_ID,
                "last_updated": date.today().isoformat(),
                "current_gw":   cur_gw,
                "season":       SEASON,
                "seeded":       False,
            },
        }
        with open(args.output, "w") as f:
            json.dump(placeholder, f, indent=2)
        print(f"Wrote pre-seed placeholder to {args.output}.")
        return

    group_a_teams = seeding[:6]
    group_b_teams = seeding[6:]

    # Round 1 — two groups of six, top 4 of each advance
    group_a = build_group("A", group_a_teams, bootstrap, gws=GROUP_GWS, advance=GROUP1_ADVANCE)
    group_b = build_group("B", group_b_teams, bootstrap, gws=GROUP_GWS, advance=GROUP1_ADVANCE)

    # Later stages only exist once the stage before them is complete. Until then
    # they're left empty (the site shows them as "to be decided"), rather than a
    # bracket guessed from a half-played table.
    def all_played(fixtures):
        return bool(fixtures) and all(f["status"] == "complete" for f in fixtures)

    stage1_done = all_played(group_a["fixtures"]) and all_played(group_b["fixtures"])
    for g in (group_a, group_b):
        for row in g["standings"]:
            row["qualified"] = stage1_done and row["qualified"]

    second = None
    if stage1_done:
        # Round 2 — re-seed the eight qualifiers into two groups of four, top 2 advance
        second = build_second_round(group_a["standings"], group_b["standings"], bootstrap)

    stage2_done = bool(second) and all_played(second["C"]["fixtures"]) and all_played(second["D"]["fixtures"])
    if second:
        for g in second.values():
            for row in g["standings"]:
                row["qualified"] = stage2_done and row["qualified"]

    # Knockout — semis + final, fed by the second-round group standings
    knockout = build_knockout(second["C"]["standings"], second["D"]["standings"], bootstrap) \
        if stage2_done else empty_knockout()

    cup_data = {
        "metadata": {
            "cup_name":   CUP_NAME,
            "league_id":  LEAGUE_ID,
            "last_updated": date.today().isoformat(),
            "current_gw": cur_gw,
            "season":     SEASON,
            "seeded":     True,
        },
        "groups": {
            "A": group_a,
            "B": group_b,
        },
        "groups2": second,   # None until the group stage is finished
        "knockout": knockout,
    }

    with open(args.output, "w") as f:
        json.dump(cup_data, f, indent=2)

    print(f"\nDone! Written to {args.output}")
    print(f"Round 1 — Group A advance: {[s['name'] for s in group_a['standings'] if s['qualified']]}")
    print(f"Round 1 — Group B advance: {[s['name'] for s in group_b['standings'] if s['qualified']]}")
    if second:
        print(f"Round 2 — Group C: {[t['name'] for t in second['C']['teams']]}")
        print(f"Round 2 — Group D: {[t['name'] for t in second['D']['teams']]}")
    else:
        print("Round 2 — to be decided (group stage still in progress)")


if __name__ == "__main__":
    main()
