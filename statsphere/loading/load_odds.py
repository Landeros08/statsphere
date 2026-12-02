import csv
from datetime import datetime

from statsphere.config import PROJECT_ROOT
from statsphere.replay import odds_model

ODDS_FILE = PROJECT_ROOT / "data" / "odds" / "D1_2324.csv"
FOCUS_TEAM_CSV = "Leverkusen"
FOCUS_TEAM_ID = "904"
SOURCE_REAL = "football-data.co.uk closing average"
SOURCE_MODEL = "estimated with a Poisson model fitted to the 1X2 and over/under odds"


def _price(row: dict, closing: str, opening: str) -> float:
    value = row.get(closing) or row.get(opening)
    if not value:
        raise RuntimeError(f"Missing odds column {closing} for {row['HomeTeam']} vs {row['AwayTeam']}")
    return float(value)


def read_rows() -> dict:
    rows = {}
    with open(ODDS_FILE, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if FOCUS_TEAM_CSV not in (row["HomeTeam"], row["AwayTeam"]):
                continue
            date = datetime.strptime(row["Date"], "%d/%m/%Y").date().isoformat()
            rows[date] = row
    return rows


def markets_for(sb_match: dict, rows: dict) -> dict:
    row = rows.get(sb_match["match_date"])
    if row is None:
        raise RuntimeError(f"No odds row for match {sb_match['match_id']} on {sb_match['match_date']}")
    focus_home = str(sb_match["home_team"]["home_team_id"]) == FOCUS_TEAM_ID
    if focus_home != (row["HomeTeam"] == FOCUS_TEAM_CSV):
        raise RuntimeError(f"Home and away teams do not match for {sb_match['match_id']}")
    if (int(row["FTHG"]), int(row["FTAG"])) != (sb_match["home_score"], sb_match["away_score"]):
        raise RuntimeError(f"Final score does not match for {sb_match['match_id']}")

    o1x2 = [_price(row, "AvgCH", "AvgH"), _price(row, "AvgCD", "AvgD"), _price(row, "AvgCA", "AvgA")]
    oou = [_price(row, "AvgC>2.5", "Avg>2.5"), _price(row, "AvgC<2.5", "Avg<2.5")]
    p_home, p_draw, p_away = odds_model.implied_probabilities(o1x2)
    p_over = odds_model.implied_probabilities(oou)[0]
    rate_home, rate_away = odds_model.fit_goal_rates(p_home, p_draw, p_away, p_over)
    btts = odds_model.odds_from_probabilities(odds_model.probabilities(rate_home, rate_away))["BTTS"]

    return {
        "markets": [
            {"k": "1X2", "selections": [{"sel": "HOME", "odds": round(o1x2[0], 2)},
                                        {"sel": "DRAW", "odds": round(o1x2[1], 2)},
                                        {"sel": "AWAY", "odds": round(o1x2[2], 2)}]},
            {"k": "OU_2_5", "selections": [{"sel": "OVER", "odds": round(oou[0], 2)},
                                           {"sel": "UNDER", "odds": round(oou[1], 2)}]},
            {"k": "BTTS", "selections": [{"sel": "YES", "odds": float(btts["YES"])},
                                         {"sel": "NO", "odds": float(btts["NO"])}]},
        ],
        "odds_source": {"1X2": SOURCE_REAL, "OU_2_5": SOURCE_REAL, "BTTS": SOURCE_MODEL},
        "goal_rates": {"home": rate_home, "away": rate_away},
    }
