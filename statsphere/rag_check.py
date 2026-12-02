import argparse
import sys

from statsphere.config import settings
from statsphere.connections import mongo_conn
from statsphere.queries import rag

RELATED = [
    "How did Bayer Leverkusen beat RB Leipzig?",
    "Who scored for Bayer Leverkusen against Bayern Munich?",
    "Which team created more expected goals when Leverkusen played Borussia Dortmund?",
    "How many goals has Florian Wirtz scored?",
    "What happened in the second half against Wolfsburg?",
    "Was there a red card in any Leverkusen match?",
    "How is Bayer Leverkusen's form this season?",
    "Which Leverkusen players are injured?",
    "How many shots did Leverkusen take against Mainz?",
    "Who assisted the goals against Werder Bremen?",
]
UNRELATED = [
    "What is the capital of France?",
    "How do I bake a chocolate cake?",
    "Who won the NBA finals?",
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Show retrieval distances to tune RAG_MAX_DISTANCE, or ask one question.")
    parser.add_argument("question", nargs="?", help="ask this question with the full RAG flow")
    args = parser.parse_args()
    if mongo_conn.get_db().matches.count_documents({}) == 0:
        print("Load the data first.")
        return 1
    if args.question:
        result = rag.ask(args.question)
        print(result["answer"])
        for s in result["sources"]:
            print(f"  [{s['number']}] {s['label']}  distance {s['distance']}")
        return 0
    print(f"Current RAG_MAX_DISTANCE = {settings.rag_max_distance}\n")
    related, unrelated = [], []
    for group, questions, store in (("related", RELATED, related), ("unrelated", UNRELATED, unrelated)):
        print(f"{group} questions")
        for q in questions:
            hits = rag.retrieve(q)
            best = hits[0]["distance"] if hits else None
            store.append(best)
            print(f"  {best:.3f}  {q}")
        print()
    worst_related, best_unrelated = max(related), min(unrelated)
    print(f"Highest distance among related questions:  {worst_related:.3f}")
    print(f"Lowest distance among unrelated questions: {best_unrelated:.3f}")
    if worst_related < best_unrelated:
        print(f"A good RAG_MAX_DISTANCE is between them, for example {round((worst_related + best_unrelated) / 2, 2)}")
    else:
        print("The groups overlap. Keep a value that leaves the unrelated questions out.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
