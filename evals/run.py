"""Parser eval: invented portal emails, each with the fields a careful reader would take from it.

Scoring, per email:
- confident (confidence >= threshold): right if every expected field matches, else a misread.
- not confident: the email goes to a person. Right if the case expects that ("flag", or flag_ok).
Pass bar: at least 90% right, and zero confident misreads.
"""

import json
import sys
from datetime import date
from pathlib import Path

from tracker.adapters import email_to_event
from tracker.models import EmailIn, Parsed

HERE = Path(__file__).parent
PASS_RATE = 0.9


def cases():
    return json.loads((HERE / "cases.json").read_text())


def email_of(case) -> EmailIn:
    return EmailIn.model_validate(email_to_event((HERE / case["file"]).read_bytes()).payload)


def norm(v):
    if isinstance(v, str):
        return " ".join(v.split()).casefold().rstrip(". ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return round(float(v), 2)
    return v


def wrong_fields(expected: dict, parsed: Parsed) -> list[str]:
    got = parsed.model_dump()
    return [k for k, v in expected.items() if norm(got[k]) != norm(v)]


def score(case, parsed: Parsed | None, threshold: float) -> dict:
    exp = case["expected"]
    if parsed is None:
        return {"right": False, "misread": False, "why": "parser error"}
    confident = parsed.confidence >= threshold
    if exp == "flag":
        return {"right": not confident, "misread": confident, "why": "" if not confident else "read confidently"}
    wrong = wrong_fields(exp, parsed)
    if confident:
        return {"right": not wrong, "misread": bool(wrong), "why": ", ".join(wrong)}
    return {"right": bool(case.get("flag_ok")), "misread": False, "why": "flagged"}


def evaluate(parser, threshold: float, out=sys.stdout) -> dict:
    rows = []
    for case in cases():
        try:
            parsed = parser(email_of(case))
        except Exception as e:  # counted as wrong, not as a misread
            print(f"{case['file']}: {e!r}", file=out)
            parsed = None
        rows.append(case | {"parsed": parsed and parsed.model_dump(mode="json")} | score(case, parsed, threshold))
    right = sum(r["right"] for r in rows)
    misreads = sum(r["misread"] for r in rows)
    for r in rows:
        mark = "ok " if r["right"] else ("MISREAD" if r["misread"] else "miss")
        conf = r["parsed"]["confidence"] if r["parsed"] else "-"
        print(f"{mark:8} {r['file']:32} conf={conf:<5} {r['why']}", file=out)
    rate = right / len(rows)
    passed = rate >= PASS_RATE and misreads == 0
    print(f"\n{right}/{len(rows)} right ({rate:.0%}), {misreads} confident misreads: {'PASS' if passed else 'FAIL'}",
          file=out)
    return {"right": right, "total": len(rows), "misreads": misreads, "passed": passed, "rows": rows}


def main() -> int:
    from tracker.config import load_config
    from tracker.parser import OpenAIParser

    cfg = load_config()
    return 0 if evaluate(OpenAIParser(cfg), cfg.settings.confidence_threshold)["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
