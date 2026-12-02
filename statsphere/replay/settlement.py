def winning_selections(home_goals: int, away_goals: int) -> dict:
    if home_goals > away_goals:
        result_1x2 = "HOME"
    elif home_goals < away_goals:
        result_1x2 = "AWAY"
    else:
        result_1x2 = "DRAW"
    return {
        "1X2": result_1x2,
        "OU_2_5": "OVER" if home_goals + away_goals >= 3 else "UNDER",
        "BTTS": "YES" if home_goals > 0 and away_goals > 0 else "NO",
    }


def leg_result(market: str, selection: str, home_goals: int, away_goals: int) -> str:
    return "won" if winning_selections(home_goals, away_goals)[market] == selection else "lost"


def slip_status(leg_results: list) -> str:
    if any(r == "lost" for r in leg_results):
        return "lost"
    if all(r == "won" for r in leg_results):
        return "won"
    return "pending"
