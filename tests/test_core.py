import pytest

from dejavu.agent import _format_memories, normalize_triage
from dejavu.llm import extract_json
from dejavu.memory import postmortem_text


@pytest.mark.parametrize(
    "text",
    [
        '{"a": 1}',
        'Sure! Here is the triage:\n```json\n{"a": 1}\n```',
        'Thinking... {"a": 1} hope that helps',
        'prefix {"a": "brace } in string", "b": {"c": 2}} suffix',
    ],
)
def test_extract_json_variants(text):
    assert extract_json(text)["a"] in (1, "brace } in string")


def test_extract_json_rejects_garbage():
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_normalize_drops_hallucinated_ids_and_fixes_types():
    raw = {
        "summary": "x",
        "confidence": "VERY HIGH",
        "similar_past_incidents": [{"id": "INC-2041", "why_similar": "same pool"}, {"id": "INC-9999"}],
        "recommended_steps": ["check pg_stat_statements", {"step": "", "rationale": "empty"}],
        "avoid": "restart pods",
        "estimated_time_to_mitigate_minutes": "15",
    }
    out = normalize_triage(raw, allowed_ids={"INC-2041"})
    assert [i["id"] for i in out["similar_past_incidents"]] == ["INC-2041"]
    assert out["confidence"] == "low"
    assert out["recommended_steps"] == [{"step": "check pg_stat_statements", "rationale": ""}]
    assert out["avoid"] == ["restart pods"]
    assert out["estimated_time_to_mitigate_minutes"] == 15


def test_baseline_never_shows_past_incidents():
    out = normalize_triage({"similar_past_incidents": [{"id": "INC-2041"}]}, allowed_ids=set())
    assert out["similar_past_incidents"] == []


def test_postmortem_text_includes_failed_attempts():
    text = postmortem_text(
        {"id": "INC-1", "service": "svc", "root_cause": "rc", "resolution": "fix", "what_didnt_work": "restart"}
    )
    assert "INC-1" in text and "did NOT work" in text and "restart" in text


def test_format_memories_includes_document_ids():
    block = _format_memories([{"type": "world", "when": "2026-10-01T00:00:00Z", "document_id": "INC-2041", "text": "t"}])
    assert "[INC-2041]" in block and "2026-10-01" in block
