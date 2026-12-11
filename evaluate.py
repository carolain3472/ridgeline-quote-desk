"""Scores outputs/ for RFQs 01 to 03 against answer_key/.  Usage: python evaluate.py

This is the only file that reads answer_key/. It never prints or saves an expected answer:
only scores, counts, and the numbers of the lines that are wrong.
"""

import csv
import json
import sys
from pathlib import Path

from models import THRESHOLD, Draft

ROOT = Path(__file__).resolve().parent
KEY_DIR = ROOT / "answer_key"
RESULTS = ROOT / "evaluation" / "results.json"
RFQS = ("rfq_01_email", "rfq_02_clearwater", "rfq_03_tricounty")

FIELDS = {
    "line": ("line", "line_number"),
    "quantity": ("quantity", "qty", "expected_quantity"),
    "unit": ("unit", "uom", "expected_unit"),
    "part": ("expected_part_number", "ridgeline_part_number", "expected_ridgeline_part_number", "part_number"),
}


class KeyFormatError(Exception):
    """The message may name files and fields, never values."""


# ---------------------------------------------------------------- reading the key

def rfq_for(name):
    """The RFQ a name refers to: "rfq_01_email", "rfq_01_email.txt" or "rfq_01"."""
    stem = Path(str(name or "")).stem.lower()
    return next((r for r in RFQS if stem == r or stem == r[:6] or stem.startswith(r + "_")), None)


def rows_in(data, rfq):
    """Yield (rfq, row) for every line in a JSON value, whatever it is nested in."""
    if isinstance(data, list):
        for item in data:
            yield from rows_in(item, rfq)
    elif isinstance(data, dict):
        rfq = rfq_for(data.get("rfq_id") or data.get("rfq") or data.get("file")) or rfq
        if any(name in data for name in FIELDS["part"]):
            yield rfq, data
        else:
            for name, value in data.items():
                if isinstance(value, (list, dict)):
                    yield from rows_in(value, rfq_for(name) or rfq)


def clean(value):
    if isinstance(value, str):
        value = value.strip()
        return None if value.lower() in ("", "null", "none", "n/a") else value
    return value


def number(value, where):
    value = clean(value)
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        raise KeyFormatError(f"{where}: a quantity or line is not a number") from None


def read_key():
    key = {}
    for path in sorted(KEY_DIR.rglob("*")):
        if path.suffix == ".json":
            rows = rows_in(json.loads(path.read_text(encoding="utf-8-sig")), rfq_for(path.name))
        elif path.suffix == ".csv":
            with path.open(newline="", encoding="utf-8-sig") as fh:
                rows = list(rows_in(list(csv.DictReader(fh)), rfq_for(path.name)))
        else:
            continue
        for rfq, row in rows:
            if rfq is None:
                continue  # RFQs 04 to 06 are not scored
            names = {f: next((n for n in options if n in row), None) for f, options in FIELDS.items()}
            missing = [f for f, name in names.items() if name is None]
            if missing:
                raise KeyFormatError(f"{path.name}: no field for {', '.join(missing)}")
            line = number(row[names["line"]], path.name)
            part = clean(row[names["part"]])
            if line is None or not (part is None or isinstance(part, str)):
                raise KeyFormatError(f"{path.name}: a line number or part number has an unexpected type")
            if int(line) in key.setdefault(rfq, {}):
                raise KeyFormatError(f"{path.name}: {rfq} line {int(line)} appears more than once")
            key[rfq][int(line)] = (number(row[names["quantity"]], path.name), clean(row[names["unit"]]), part)
    if absent := [r for r in RFQS if r not in key]:
        raise KeyFormatError(f"no expected lines found for {', '.join(absent)}")
    return key


# ---------------------------------------------------------------- scoring

def same(a, b):
    return a == b or (isinstance(a, str) and isinstance(b, str) and a.upper() == b.upper())


def score(expected, lines):
    """Lines are paired by line number. A missing or extra line counts as wrong."""
    c = dict(lines=0, extracted=0, missing=0, extra=0, tp=0, fp=0, fn=0, null_null=0,
             output=len(lines), review=0, clear=0, clear_part_ok=0, clear_all_ok=0)
    wrong = []
    for n in sorted(expected.keys() | lines.keys()):
        want, got = expected.get(n), lines.get(n)
        problems = []
        c["lines"] += 1
        if got is None:
            c["missing"] += 1
            problems.append("missing")
        elif want is None:
            c["extra"] += 1
            problems.append("extra")
        else:
            problems += [f for f, ok in (("quantity", want[0] == got.quantity), ("unit", same(want[1], got.unit)))
                         if not ok]
        extracted = not problems
        c["extracted"] += extracted

        want_part, got_part = want and want[2], got and got.ridgeline_part_number
        part_ok = got_part is not None and same(want_part, got_part)
        c["tp"] += part_ok
        c["fp"] += got_part is not None and not part_ok
        c["fn"] += want_part is not None and not part_ok  # a wrong part is both FP and FN
        c["null_null"] += bool(want and got) and want_part is None and got_part is None
        if (want_part or got_part) and not part_ok:
            problems.append("part")
        if got:
            c["review"] += got.needs_review
            if not got.needs_review:
                c["clear"] += 1
                c["clear_part_ok"] += part_ok
                c["clear_all_ok"] += part_ok and extracted
        if problems:
            wrong.append({"line": n, "wrong": problems, "needs_review": got.needs_review if got else None})
    return c, wrong


def ratio(a, b):
    return round(a / b, 4) if b else 0.0


def metrics(c):
    return {
        "extraction_accuracy": ratio(c["extracted"], c["lines"]),
        "match_precision": ratio(c["tp"], c["tp"] + c["fp"]),
        "match_recall": ratio(c["tp"], c["tp"] + c["fn"]),
        "review_rate": ratio(c["review"], c["output"]),
        "no_review_precision": ratio(c["clear_part_ok"], c["clear"]),
        "no_review_fully_correct": ratio(c["clear_all_ok"], c["clear"]),
    }


def main():
    try:
        key = read_key()
    except KeyFormatError as exc:
        sys.exit(f"Cannot use answer_key: {exc}")
    per_rfq, wrong, total = {}, {}, {}
    for rfq in RFQS:
        path = ROOT / "outputs" / f"{rfq}.json"
        if not path.exists():
            sys.exit(f"{path.name} not found: run python pipeline.py first")
        draft = Draft.model_validate_json(path.read_text(encoding="utf-8"))
        per_rfq[rfq], wrong[rfq] = score(key[rfq], {l.line: l for l in draft.lines})
        total = {k: total.get(k, 0) + v for k, v in per_rfq[rfq].items()}

    print(f"Threshold: {THRESHOLD:.2f}\n")
    print(f"{'RFQ':<20}{'Extract':>9}{'Precision':>11}{'Recall':>8}{'Review':>8}{'TP':>5}{'FP':>4}{'FN':>4}")
    for name, c in [*per_rfq.items(), ("Total", total)]:
        m = metrics(c)
        print(f"{name:<20}{m['extraction_accuracy']:>9.1%}{m['match_precision']:>11.1%}{m['match_recall']:>8.1%}"
              f"{m['review_rate']:>8.1%}{c['tp']:>5}{c['fp']:>4}{c['fn']:>4}")
    m = metrics(total)
    print(f"\nExtraction: {total['extracted']} of {total['lines']} lines "
          f"({total['missing']} missing, {total['extra']} extra)")
    print(f"Null in both (not a TP): {total['null_null']}")
    print(f"Lines without review: {total['clear']}, part correct in {total['clear_part_ok']} "
          f"({m['no_review_precision']:.1%}), everything correct in {total['clear_all_ok']} "
          f"({m['no_review_fully_correct']:.1%})")
    for rfq, items in wrong.items():
        for w in items:
            status = {True: "in review", False: "NOT in review", None: "no output line"}[w["needs_review"]]
            print(f"  wrong: {rfq} line {w['line']}: {', '.join(w['wrong'])} ({status})")

    result = {"threshold": THRESHOLD, **{k: m.pop(k) for k in ("extraction_accuracy", "match_precision", "match_recall")},
              "additional_metrics": {**m, "counts": total, "rfqs": list(RFQS),
                                     "per_rfq": {r: {**metrics(c), "tp": c["tp"], "fp": c["fp"], "fn": c["fn"]}
                                                 for r, c in per_rfq.items()},
                                     "wrong_lines": wrong}}
    RESULTS.parent.mkdir(exist_ok=True)
    RESULTS.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved {RESULTS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
