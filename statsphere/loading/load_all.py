import argparse
import random
import sys
import time
from datetime import datetime, timezone

from statsphere.connections import cassandra_conn, dgraph_conn, mongo_conn
from statsphere.loading import (dgraph_bulk, download_statsbomb, load_catalog, load_history, load_texts,
                                seed_predictions, seed_social, seed_users)
from statsphere.schema import cassandra_schema, chroma_collections, dgraph_schema, mongo_schema

SCHEMAS = [cassandra_schema, mongo_schema, dgraph_schema, chroma_collections]


class Timer:
    def __init__(self):
        self.start = time.time()

    def step(self, text: str):
        print(f"[{time.time() - self.start:6.1f}s] {text}", flush=True)


def _verify(users: list, catalog: dict) -> bool:
    print("\nShared ID check")
    ok = True
    db = mongo_conn.get_db()
    session = cassandra_conn.get_session()
    sample_users = [users[0], users[1], users[len(users) // 2]]
    for u in sample_users:
        in_mongo = db.users.count_documents({"_id": u["_id"]}) == 1
        in_dgraph = len(dgraph_conn.query(f'{{ q(func: eq(user_id, "{u["_id"]}")) {{ uid }} }}')["q"]) == 1
        row = session.execute("SELECT activity_type FROM user_activity_by_day WHERE user_id = %s AND activity_date = %s",
                              (u["_id"], u["created_at"].date())).all()
        in_cassandra = any(r.activity_type == "REGISTER" for r in row)
        good = in_mongo and in_dgraph and in_cassandra
        ok = ok and good
        print(f"  {'OK' if good else 'FAIL':<5} user {u['_id']} ({u['username']}): MongoDB {in_mongo}, Dgraph {in_dgraph}, Cassandra {in_cassandra}")
    finished = next(m for m in catalog["matches"] if m["status"] == "finished")
    mid = finished["_id"]
    in_mongo = db.matches.count_documents({"_id": mid, "final_stats": {"$ne": None}}) == 1
    in_dgraph = len(dgraph_conn.query(f'{{ q(func: eq(match_id, "{mid}")) {{ uid }} }}')["q"]) == 1
    state = session.execute("SELECT status FROM match_state WHERE match_id = %s", (mid,)).one()
    in_cassandra = state is not None and state.status == "finished"
    in_chroma = len(chroma_collections.get_collection("match_reports").get(where={"match_id": mid})["ids"]) > 0
    good = in_mongo and in_dgraph and in_cassandra and in_chroma
    ok = ok and good
    print(f"  {'OK' if good else 'FAIL':<5} match {mid} ({finished['home_team']['name']} vs {finished['away_team']['name']}): "
          f"MongoDB {in_mongo}, Dgraph {in_dgraph}, Cassandra {in_cassandra}, ChromaDB {in_chroma}")
    return ok


def _summary() -> None:
    db = mongo_conn.get_db()
    print("\nMongoDB")
    for name in ["competitions", "teams", "players", "matches", "users", "betslips"]:
        print(f"  {name:<14} {db[name].count_documents({}):>6}")
    for status in ["finished", "scheduled"]:
        print(f"  matches {status:<9} {db.matches.count_documents({'status': status}):>5}")
    for status in ["won", "lost", "pending"]:
        print(f"  betslips {status:<8} {db.betslips.count_documents({'status': status}):>5}")
    print("\nDgraph")
    for t in ["User", "Team", "Match", "Prediction", "Pick", "Comment"]:
        print(f"  {t:<14} {dgraph_bulk.count_type(t):>6}")
    for p in ["follows", "favorite_team", "likes"]:
        print(f"  {p + ' edges':<20} {dgraph_bulk.count_edges(p):>6}")
    print("\nChromaDB")
    for name in chroma_collections.COLLECTIONS:
        print(f"  {name:<16} {chroma_collections.get_collection(name).count():>6}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Load the StatSphere dataset into the four databases.")
    parser.add_argument("--reset", action="store_true", help="delete every schema and its data before loading")
    parser.add_argument("--finished", type=int, default=24, help="number of matches loaded as already played")
    parser.add_argument("--users", type=int, default=200, help="number of demo users")
    parser.add_argument("--seed", type=int, default=2023, help="random seed for the demo data")
    parser.add_argument("--skip-download", action="store_true", help="use the StatsBomb files already downloaded")
    args = parser.parse_args()

    if not args.reset and mongo_conn.get_db().users.estimated_document_count() > 0:
        print("Data is already loaded. Run again with --reset to delete it and load from zero.")
        return 1

    timer = Timer()
    rng = random.Random(args.seed)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    for module in SCHEMAS:
        if args.reset:
            module.drop()
        module.create()
    timer.step("Schemas ready")

    if not args.skip_download:
        download_statsbomb.download()
    timer.step("StatsBomb files ready")

    catalog = load_catalog.build(args.finished, now)
    counts = load_catalog.write_mongo(catalog)
    graph = load_catalog.write_dgraph(catalog)
    timer.step(f"Catalog loaded: {counts}")

    history = load_history.load(catalog)
    timer.step(f"Match history loaded into Cassandra and MongoDB: {history['summary']}")

    users = seed_users.generate(rng, catalog, now, args.users)
    follows = seed_social.generate_follows(rng, users, now)
    slips = seed_predictions.generate(rng, users, catalog, now)
    likes, comments = seed_social.generate_reactions(rng, users, follows, slips, catalog, now)
    activity = seed_social.generate_activity(rng, users, follows, slips, comments, catalog, now)
    timer.step(f"Generated {len(users)} users, {len(follows)} follows, {len(slips)} slips, "
               f"{len(likes)} likes, {len(comments)} comments, {len(activity)} activity rows")

    seed_users.write_mongo(users, catalog)
    seed_predictions.write_mongo(slips)
    timer.step("Users and bet slips written to MongoDB")

    user_uids = seed_users.write_dgraph(users, graph["team_uids"])
    seed_social.write_follows(follows, user_uids)
    prediction_uids = seed_predictions.write_dgraph(slips, user_uids, graph["match_uids"])
    seed_social.write_reactions(likes, comments, user_uids, prediction_uids)
    timer.step("Social graph written to Dgraph")

    feed_rows = seed_predictions.write_cassandra(slips)
    activity_rows = seed_social.write_activity(activity)
    timer.step(f"Prediction feed ({feed_rows} rows) and activity log ({activity_rows} rows) written to Cassandra")

    texts = load_texts.load(rng, catalog, history["report_chunks"], now)
    timer.step(f"Texts embedded into ChromaDB: {texts}")

    _summary()
    ok = _verify(users, catalog)
    print("\nDataset loaded in every engine." if ok else "\nThe shared ID check failed.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
