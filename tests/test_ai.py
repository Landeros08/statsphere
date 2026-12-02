import pytest

from statsphere.config import PROJECT_ROOT
from statsphere.connections import llm_client
from statsphere.queries import rag
from statsphere.rag_check import RELATED, UNRELATED
from statsphere.schema import chroma_collections
from tests.helpers import ok


def test_fr39_rag_answers(api, monkeypatch):
    lines = []
    for question in RELATED:
        result = ok(api.post("/ask", {"question": question}))
        assert result["used_llm"] is True and result["answer"].strip()
        assert result["sources"] and all(s["distance"] <= result["max_distance"] for s in result["sources"])
        assert [s["number"] for s in result["sources"]] == list(range(1, len(result["sources"]) + 1))
        lines += [f"Q: {question}", f"A: {result['answer'].strip()}"]
        lines += [f"   [{s['number']}] {s['label']} (distance {s['distance']})" for s in result["sources"]]
        lines.append("")

    def no_llm(*args, **kwargs):
        raise AssertionError("the LLM must not be called for an unrelated question")

    monkeypatch.setattr(llm_client, "chat", no_llm)
    result = ok(api.post("/ask", {"question": UNRELATED[0]}))
    assert result["answer"] == rag.NO_ANSWER and result["used_llm"] is False and result["sources"] == []
    assert result["closest_distance"] > result["max_distance"]
    lines += [f"Q: {UNRELATED[0]}", f"A: {result['answer']} (closest distance {result['closest_distance']})"]
    out = PROJECT_ROOT / "tests" / "results" / "rag_answers.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_fr40_filtered_search(api):
    hits = ok(api.get("/search/semantic", q="late comeback", team_id="904", **{"from": "2023-10-01"}))
    assert hits
    for hit in hits:
        meta = hit["metadata"]
        if meta["doc_type"] == "match_report":
            assert "904" in (meta["home_team_id"], meta["away_team_id"])
        else:
            assert meta["team_id"] == "904"
        assert meta["match_date"] >= 20231001
    distances = [h["distance"] for h in hits]
    assert distances == sorted(distances)
    assert api.get("/search/semantic", q="late comeback", **{"from": "2023-13-01"}).status_code == 400


def test_fr41_similar_matches(api, finished_match):
    similar = ok(api.get(f"/matches/{finished_match['_id']}/similar"))
    assert len(similar) == 5
    ids = [s["match_id"] for s in similar]
    assert finished_match["_id"] not in ids and len(set(ids)) == 5
    found = chroma_collections.get_collection("match_reports").get(ids=[f"{m}:summary:0" for m in ids],
                                                                    include=["metadatas"])
    assert len(found["ids"]) == 5 and all(m["chunk_type"] == "summary" for m in found["metadatas"])
    distances = [s["distance"] for s in similar]
    assert distances == sorted(distances)


@pytest.fixture
def note(api):
    created = ok(api.post("/admin/notes", {
        "team_id": "904", "kind": "injury", "author": "pytest",
        "text": "Victor Boniface injured his adductor muscle in training and the Leverkusen striker "
                "will miss the next three weeks while he recovers with the medical staff."}), 201)
    yield created
    chroma_collections.get_collection("analyst_notes").delete(where={"note_id": created["note_id"]})


def test_fr42_new_note(api, note):
    assert note["chunks"] == 1
    hits = ok(api.get("/search/semantic", q="Boniface adductor muscle injury, out for three weeks", team_id="904"))
    assert hits and hits[0]["metadata"].get("note_id") == note["note_id"]
    assert hits[0]["metadata"]["kind"] == "injury"
    assert api.post("/admin/notes", {"team_id": "904", "text": "too short"}).status_code == 400
