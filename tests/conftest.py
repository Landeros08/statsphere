import csv
import re
import time
import uuid

import pytest

from statsphere.config import PROJECT_ROOT
from statsphere.connections import cassandra_conn, dgraph_conn, mongo_conn
from statsphere.replay.replay_engine import ReplayEngine
from tests.helpers import (Api, ok, scorers, season_goals, source_events, source_goals, state, wait_until,
                           winner_selection, written_goals)

RESULTS_DIR = PROJECT_ROOT / "tests" / "results"
RUN = uuid.uuid4().hex[:5]
SCHEDULED_NEEDED = 5
RESULTS = []


def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        found = re.search(r"test_fr(\d+)", report.nodeid)
        outcome = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}[report.outcome]
        if report.when != "call" and report.outcome == "failed":
            outcome = "ERROR"
        RESULTS.append([f"FR-{found.group(1)}" if found else "", report.nodeid.split("/")[-1], outcome,
                        f"{report.duration:.2f}"])


def pytest_sessionfinish(session, exitstatus):
    if not RESULTS:
        return
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with open(RESULTS_DIR / "results.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["requirement", "test", "result", "seconds"])
        writer.writerows(sorted(RESULTS, key=lambda r: r[0]))


@pytest.fixture(scope="session")
def db():
    database = mongo_conn.get_db()
    if database.matches.count_documents({}) == 0:
        pytest.exit("Load the data first: python -m statsphere.loading.load_all --reset", returncode=2)
    return database


@pytest.fixture(scope="session")
def api(db):
    return Api()


@pytest.fixture(scope="session")
def dq():
    return dgraph_conn.query


@pytest.fixture(scope="session")
def cass():
    return cassandra_conn.get_session()


@pytest.fixture(scope="session")
def unique():
    return lambda name: f"t{RUN}_{name}"[:20]


@pytest.fixture(scope="session")
def new_user(api, unique):
    def create(name: str, country: str = "MX") -> dict:
        username = unique(name)
        return ok(api.post("/users", {"username": username, "email": f"{username}@mail.com", "country": country}), 201)
    return create


@pytest.fixture(scope="session")
def finished_match(db):
    return db.matches.find_one({"status": "finished", "final_stats": {"$ne": None}}, sort=[("kickoff", 1)])


@pytest.fixture(scope="session")
def plan(db):
    scheduled = list(db.matches.find({"status": "scheduled"}).sort("kickoff", 1))
    if len(scheduled) < SCHEDULED_NEEDED:
        pytest.skip(f"Only {len(scheduled)} scheduled matches are left and the suite needs {SCHEDULED_NEEDED}. "
                    "Reload with: python -m statsphere.loading.load_all --reset --skip-download")
    with_goals = [m for m in scheduled if sum(source_goals(m).values()) > 0]
    replay = with_goals[-1] if with_goals else scheduled[-1]
    rest = [m for m in scheduled if m["_id"] != replay["_id"]]
    return {"replay": replay, "background": rest[-1], "betting": rest[:3]}


@pytest.fixture(scope="session")
def replayed(api, db, plan, new_user):
    match = plan["replay"]
    mid = match["_id"]
    goals = source_goals(match)
    scored = scorers(mid)
    before = {pid: season_goals(db, pid) for pid in scored}
    bettor = new_user("bettor")
    pick = winner_selection(goals)
    slip = ok(api.post("/betslips", {"user_id": bettor["_id"], "stake": 50,
                                     "selections": [{"match_id": mid, "market": "1X2", "selection": pick}]}), 201)
    pending = [s["_id"] for s in db.betslips.find({"status": "pending", "selections.match_id": mid}, {"_id": 1})]
    result = ReplayEngine(mid, 60, instant=True).run()
    return {"match": db.matches.find_one({"_id": mid}), "result": result, "goals": goals, "scorers": scored,
            "goals_before": before, "bettor": bettor, "slip": slip, "pick": pick, "pending_before": pending,
            "events": source_events(mid)}


@pytest.fixture(scope="session")
def background(api, db, plan, replayed):
    match = plan["background"]
    mid = match["_id"]
    seen = []

    def status_is(wanted):
        s = state(mid)
        doc = db.matches.find_one({"_id": mid}, {"status": 1})
        return s if s and s["status"] == wanted and doc["status"] == wanted else None

    def log_tail():
        path = PROJECT_ROOT / "data" / "replay_logs" / f"{mid}.log"
        return path.read_text(encoding="utf-8")[-800:] if path.exists() else ""

    started = ok(api.post(f"/admin/matches/{mid}/replay/start", {"speed": 60}))
    try:
        wait_until(lambda: status_is("live"), 180, "the replay to go live")
    except AssertionError as error:
        raise AssertionError(f"{error}\n{log_tail()}")
    seen.append("live")
    samples = []
    end = time.monotonic() + 150
    while time.monotonic() < end:
        current = state(mid)
        samples.append({"minute": current["minute"], "home": current["home_score"], "away": current["away_score"]})
        if current["minute"] >= 20:
            break
        time.sleep(10)
    ok(api.post(f"/admin/matches/{mid}/replay/pause"))
    paused = wait_until(lambda: status_is("paused"), 60, "the replay to pause")
    seen.append("paused")
    time.sleep(1)
    snapshot = {"state": state(mid), "written": written_goals(match),
                "odds": ok(api.get(f"/matches/{mid}/odds")),
                "history": {k: ok(api.get(f"/matches/{mid}/odds/{k}/history")) for k in ("1X2", "OU_2_5", "BTTS")}}
    ok(api.post(f"/admin/matches/{mid}/replay/resume"))
    wait_until(lambda: status_is("live"), 60, "the replay to resume")
    seen.append("live")
    ok(api.post(f"/admin/matches/{mid}/replay/stop"))
    wait_until(lambda: db.matches.find_one({"_id": mid, "status": "finished", "final_stats": {"$ne": None}}), 600,
               "the replay to finish and settle")
    final = state(mid)
    seen.append(final["status"])
    restart = api.post(f"/admin/matches/{mid}/replay/start", {"speed": 5})
    return {"match": db.matches.find_one({"_id": mid}), "started": started, "statuses": seen, "samples": samples,
            "paused": paused, "snapshot": snapshot, "final": final, "final_written": written_goals(match),
            "restart_status": restart.status_code, "goals": source_goals(match)}
