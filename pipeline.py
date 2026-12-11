"""Reads rfqs/ and writes one validated JSON per RFQ to outputs/.  Usage: python pipeline.py"""

import os
import sys
from pathlib import Path

import anthropic
from dotenv import load_dotenv

from extract import extract
from matching import Matcher
from models import THRESHOLD, Draft

ROOT = Path(__file__).resolve().parent
OUTPUTS = ROOT / "outputs"


def save(draft: Draft):
    """The only place that writes output. Re-validates the exact text that goes to disk."""
    text = draft.model_dump_json(indent=2)
    Draft.model_validate_json(text)
    OUTPUTS.mkdir(exist_ok=True)
    target = OUTPUTS / f"{draft.rfq_id}.json"
    temp = target.with_suffix(".tmp")
    temp.write_text(text + "\n", encoding="utf-8")
    temp.replace(target)


def main():
    load_dotenv(ROOT / ".env")
    model = os.environ.get("LLM_MODEL")
    if not os.environ.get("ANTHROPIC_API_KEY") or not model:
        sys.exit("Set ANTHROPIC_API_KEY and LLM_MODEL in .env")
    client = anthropic.Anthropic()
    matcher = Matcher(ROOT / "products.csv", ROOT / "cross_reference.csv")

    counts, errors = [], []
    for path in sorted((ROOT / "rfqs").iterdir()):
        if path.suffix not in (".txt", ".pdf", ".xlsx", ".png"):
            continue
        print(path.name)
        try:
            draft = extract(path, ROOT / "customers.csv", client, model)
            draft.lines = matcher.match_lines(draft.lines)
            save(draft)
        except (anthropic.APIError, ValueError, OSError) as exc:
            # No answer to validate (e.g. network or key problem): write nothing.
            errors.append(path.stem)
            print(f"  ERROR, nothing saved: {type(exc).__name__}: {exc}")
            continue
        counts.append((draft.rfq_id, draft.customer_id or "-", len(draft.lines),
                       sum(l.ridgeline_part_number is not None for l in draft.lines),
                       sum(l.needs_review for l in draft.lines),
                       sum("validation_failed" in l.flags for l in draft.lines)))

    print(f"\nReview threshold: {THRESHOLD:.2f}")
    print(f"{'RFQ':<26}{'Customer':<10}{'Lines':>6}{'Matched':>9}{'Review':>8}{'Failed':>8}")
    for rfq, customer, *numbers in counts:
        print(f"{rfq:<26}{customer:<10}" + "{:>6}{:>9}{:>8}{:>8}".format(*numbers))
    print(f"{'Total':<36}" + "{:>6}{:>9}{:>8}{:>8}".format(*(sum(c[i] for c in counts) for i in range(2, 6))))
    if errors:
        sys.exit(f"Not saved: {', '.join(errors)}")


if __name__ == "__main__":
    main()
