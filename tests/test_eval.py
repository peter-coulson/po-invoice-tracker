"""The parser eval: the scorer itself, and the OpenAI parser against the pass bar."""

import io

import pytest

from evals.run import cases, email_of, evaluate
from tracker.models import Parsed

FIELDS = ["po_number", "amount", "end_date", "invoice_number", "rejection_reason"]


def perfect(email):
    case = next(c for c in cases() if email_of(c).message_id == email.message_id)
    exp = case["expected"]
    if exp == "flag":
        return Parsed(kind="other", **{f: None for f in FIELDS}, confidence=0.2)
    return Parsed(**{f: None for f in FIELDS} | exp, confidence=0.95)


def test_there_are_enough_cases_and_all_emails_load():
    cs = cases()
    assert len(cs) >= 15
    for c in cs:
        assert email_of(c).body.strip()


def test_a_perfect_reader_passes():
    result = evaluate(perfect, 0.8, out=io.StringIO())
    assert result["passed"] and result["right"] == result["total"]


def test_one_confident_misread_fails():
    def one_wrong(email):
        p = perfect(email)
        if p.kind == "po_created":
            return p.model_copy(update={"amount": p.amount + 1})
        return p

    result = evaluate(one_wrong, 0.8, out=io.StringIO())
    assert result["misreads"] > 0 and not result["passed"]


def test_flagging_everything_fails():
    result = evaluate(lambda e: perfect(e).model_copy(update={"confidence": 0.1}), 0.8, out=io.StringIO())
    assert not result["passed"] and result["misreads"] == 0


@pytest.mark.openai
def test_openai_parser_meets_the_bar():
    from tracker.config import load_config
    from tracker.parser import OpenAIParser

    cfg = load_config()
    out = io.StringIO()
    result = evaluate(OpenAIParser(cfg), cfg.settings.confidence_threshold, out=out)
    assert result["passed"], out.getvalue()
