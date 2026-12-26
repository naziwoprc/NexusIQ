"""Tests for the answer verifier (numeric grounding check)."""
from __future__ import annotations

from app.agents.verifier import Whitelist, verify_answer


def test_whitelist_accepts_exact_and_rounded_values() -> None:
    wl = Whitelist([296317.3, 438691.81, -32.45, 0.9401])
    assert wl.contains(296317.3)
    assert wl.contains(296317)  # rounded to 0 decimals
    assert wl.contains(296317.3) and wl.contains(438692) and wl.contains(-32.45)
    assert wl.contains(0.94) and wl.contains(0.9401)
    assert wl.contains(296317.30 * 1.004)  # within 0.5% relative tolerance
    assert not wl.contains(296317.30 * 1.02)
    assert not wl.contains(999999.99)


def test_verify_answer_passes_grounded_text_and_flags_invented_numbers() -> None:
    evidence = {"facts": {"headline": {"net_cur": 296317.30, "net_prev": 438691.81, "net_pct": -32.45}}}
    ok = verify_answer(
        "Net revenue fell 32.45% from $438,691.81 to $296,317.30 (about $296,317).",
        [evidence],
    )
    assert ok["status"] == "verified" and ok["unverified_count"] == 0 and ok["checked"] == 4

    bad = verify_answer(
        "Net revenue fell 42.1% from $438,691.81 to $296,317.30, led by a $999,999.99 refund.",
        [evidence],
    )
    assert bad["status"] == "mismatch"
    assert "42.1" in bad["unverified"]
    assert "999,999.99" in bad["unverified"]
    assert bad["unverified_count"] == 2


def test_verify_answer_ignores_code_blocks_and_inline_code() -> None:
    evidence = [{"value": 671}]
    text = "There were **671** completed orders.\n```sql\nSELECT 12345 AS magic_number\n```\nRun `LIMIT 500` next time."
    res = verify_answer(text, evidence, extra_texts=["Completed orders: 671"])
    assert res["status"] == "verified", res
    assert res["unverified_count"] == 0


def test_verify_answer_counts_extra_text_numbers() -> None:
    res = verify_answer("Net revenue was $296,317.30 (June 2026).", [{"x": 1}], extra_texts=["June 2026 = 296317.3"])
    assert res["status"] == "verified"
    assert res["unverified_count"] == 0


def test_verifier_is_a_source_check_not_a_truth_check() -> None:
    """Known limitation, pinned: the verifier checks that a number exists in the evidence, not
    that the sentence using it is true. Both sentences below pass against Laptops: -47.4%."""
    evidence = [{"category": "Laptops", "change_pct": -47.4}]
    assert verify_answer("Monitors fell 47.4%", evidence)["status"] == "verified"
    assert verify_answer("Laptops rose 47.4%", evidence)["status"] == "verified"


def test_numbers_only_in_the_question_are_not_accepted_as_evidence() -> None:
    """The question text must not be passed as a number source (the graph no longer does)."""
    evidence = [{"net_revenue": 296317.30, "change_pct": -32.45}]
    assert verify_answer("Revenue fell 90%.", evidence)["status"] == "mismatch"
    assert verify_answer("Revenue fell 90%.", evidence)["unverified"] == ["90"]
    # Passing the question would have accepted the made-up 90% — that is why it is excluded.
    assert verify_answer("Revenue fell 90%.", evidence, extra_texts=["did revenue fall 90%?"])["status"] == "verified"
