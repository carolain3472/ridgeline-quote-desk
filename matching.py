"""Part matching with plain code: Ridgeline code, then cross-reference, then description."""

import csv
import re
from collections import defaultdict

from rapidfuzz import fuzz

from extract import CLEAR_QUANTITY, LEADING_QUANTITY, UNIT_WORDS, squash, unit_code
from models import Line, must_review

# Confidence by method. These are starting values chosen by hand, not measured probabilities.
RIDGELINE_CODE = 1.00
CROSS_REFERENCE_CONFIRMED = 0.97    # the customer's description agrees with the product
CROSS_REFERENCE_CODE_ONLY = 0.90    # there is no description to compare
CONFLICT = 0.50                     # the code and the description disagree
DESCRIPTION_MAX = 0.95              # a perfect text score is still not an exact code
MIN_TEXT_SCORE = 70                 # rapidfuzz score (0-100) below this is no match
TIE_MARGIN = 2                      # products this close in score are a tie

RIDGELINE_RE = re.compile(r"\bRL\d{6}\b", re.I)
COMPETITOR_RE = re.compile(r"\b(?:APX-[A-Z0-9-]+|NF-\d+|MRD\d+)\b", re.I)
PAST_ORDER_RE = re.compile(r"\b(?:last|previous|prior) (?:order|time)\b|\bthe usual\b", re.I)
SAME_AS_RE = re.compile(r"\bsame as (?:above|line (\d+)),?\s*(?:but|except)\s+(.+)", re.I)

# ---------------------------------------------------------------- text normalisation

NUM = r"(\d+(?:\.\d+)?(?:-\d+/\d+|/\d+)?)"
REWRITES = [(re.compile(p), r) for p, r in (
    (r"[“”″]", '"'),
    (r"(\d),(\d{3})\b", r"\1\2"),
    (r"(?<![\d/])(\d+)\s+(\d/\d)", r"\1-\2"),                      # 1 1/2 -> 1-1/2
    (r'(\d)\s*(?:"|(?:in|inch|inches)\b)', r"\1 "),                # 2" / 2 in -> 2
    (r"\bv[- ]belt", "vbelt"), (r"\bo[- ]ring", "oring"),
    (r"\bfood[- ]grade", "foodgrade"), (r"\bbuna-n\b", "buna"),
    (r"\bjic\s*-?\s*0?(\d+)", r"jic\1"), (r"\bas568-", ""),
    (r"\baw\s*(\d+)", r"aw\1"),
    (r"\bgr(?:ade)?\.?\s*(\d)\b", r"g\1"),
    (NUM + r"\s*(?:#|lbs?\b)", r"\1lb "),
    (NUM + r"[\s-]*(hp|rpm|micron|phase|gal|oz|ft|mil|psi|wog|ml|vac)(?:lons?)?\b", r"\1\2"),
    (r"(\d{4})\s*-?\s*(2rs|zz)\b", r"\1 \2"),
    (r"\bsealed\b", "2rs"), (r"\bshielded\b", "zz"),
    (r"\b(?:stainless steel|stainless|ss)\b", "stainless"),
    (r"(\d+/\d+)-(\d{2})(?![\d/])", r"\1 \2tpi"),                  # 1/2-13 -> 1/2 13tpi
    (r"\b(?:box|case|cs|pack) of (\d+)", r"pack\1"),
    (r"\bhex cap screws?\b", "hex bolt"), (r"\bhyd\b\.?", "hydraulic"),
    (r"\bfp\b", "full port"), (r"\bthk\b", "thick"), (r"\bbrgs?\b", "bearing"),
)]
GLOVE_SIZES = {"s": "s", "small": "s", "m": "m", "medium": "m", "l": "l", "large": "l", "xl": "xl", "x-large": "xl"}
STOPWORDS = {"x", "a", "an", "the", "of", "to", "for", "and", "or", "with", "size", "is", "as"}
SPEC_WORDS = {"zz", "brass", "stainless", "steel", "cellulose", "glass", "buna", "nitrile", "foodgrade",
              "lithium", "tefc", "copper", "galvanized", "polyurethane", "blue", "red", "black",
              "straight", "elbow", "tee"}


def tokens(text):
    text = text.lower()
    for pattern, replacement in REWRITES:
        text = pattern.sub(replacement, text)
    words = [w.strip(".-/") for w in re.split(r"[^a-z0-9./#-]+", text)]
    words = [w for w in words if w]
    if any(w.startswith("glove") for w in words):
        words = [f"size:{GLOVE_SIZES[w]}" if w in GLOVE_SIZES else w for w in words]
    words = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") and w.isalpha() else w for w in words]
    return [w for w in words if w not in STOPWORDS]


def specs(words):
    """Sizes, ratings, grades and materials: these must match exactly, never approximately."""
    return {w for w in words if re.search(r"\d", w) or w in SPEC_WORDS or w.startswith("size:")}


def apply_changes(words, changes):
    """"3hp" becomes "5hp" when a later message says 5HP. Only a rating of the same kind is replaced."""
    for change in changes:
        for new in tokens(change):
            kind = re.fullmatch(r"[\d./-]+([a-z]+)", new)
            if kind:
                words = [new if re.fullmatch(rf"[\d./-]+{kind[1]}", w) else w for w in words]
    return words


def item_text(text, quantity):
    """The item description only: no codes, quantities or side comments."""
    text = COMPETITOR_RE.sub(" ", RIDGELINE_RE.sub(" ", text))
    text = re.sub(r"\([^()\d]*\)", " ", text)
    leading = LEADING_QUANTITY.match(text)
    if leading and int(leading["n"]) == quantity:  # keep the 6205 in "6205 bearings qty 24"
        text = text[leading.end():]
    for pattern in CLEAR_QUANTITY:
        text = pattern.sub(" ", text)
    text = re.sub(rf"\b(?:a )?(?:few|some|several)\s+(?:{UNIT_WORDS})\b", " ", text, flags=re.I)
    return squash(re.sub(rf"^\s*(?:{UNIT_WORDS})\b", " ", text, flags=re.I)).strip(" ,-")


# ---------------------------------------------------------------- matcher

class Matcher:
    def __init__(self, products_csv, cross_reference_csv):
        with open(products_csv, newline="", encoding="utf-8") as fh:
            self.products = {r["part_number"]: r for r in csv.DictReader(fh)}
        self.cross = defaultdict(list)
        with open(cross_reference_csv, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                self.cross[row["competitor_part_number"].upper()].append(row)
        self.words = {p: tokens(r["description"]) for p, r in self.products.items()}

    def match_lines(self, lines):
        return [self.match(line, lines) for line in lines]

    def match(self, line: Line, lines):
        if {"stub", "validation_failed"} & set(line.flags):
            return line
        flags = [f for f in line.flags if f != "part_not_matched"]
        notes = [line.note] if line.note else []
        text = self.resolve_reference(line, lines, flags, notes)
        words = apply_changes(tokens(item_text(text, line.quantity)), line.changes)

        part = method = confidence = None
        for step in (self.by_ridgeline_code, self.by_cross_reference, self.by_description):
            part, method, confidence = step(line, words, flags, notes)
            if part:
                break
        if part:
            part = self.replace_discontinued(part, flags, notes)
        else:
            flags.append("part_not_matched")
            method = confidence = None
        unit = self.check_unit(line.unit, part, method, flags, notes)

        flags = list(dict.fromkeys(flags))
        return Line(line=line.line, as_written=line.as_written, quantity=line.quantity, unit=unit,
                    ridgeline_part_number=part, match_method=method, confidence=confidence,
                    needs_review=must_review(part, confidence, flags), flags=flags,
                    note="; ".join(notes) or None)

    def resolve_reference(self, line, lines, flags, notes):
        """Expand 'same as above but 1/2"' using the earlier line."""
        same = SAME_AS_RE.search(line.as_written)
        if not same:
            return line.as_written
        flags.append("refers_to_other_line")
        number = int(same[1]) if same[1] else line.line - 1
        size = r'\d+(?:[- ]\d+/\d+|/\d+)?\s*(?:"|in\b)'
        new = re.search(size, same[2], re.I)
        if not 1 <= number < line.line or not new:
            return ""
        base = item_text(lines[number - 1].as_written, lines[number - 1].quantity)
        text, changed = re.subn(size, lambda _: new[0], base, count=1, flags=re.I)
        if not changed:
            return ""
        notes.append(f"read as: {text}")
        return text

    # 1. Ridgeline code
    def by_ridgeline_code(self, line, words, flags, notes):
        codes = {c.upper() for c in RIDGELINE_RE.findall(line.as_written)}
        known = [c for c in codes if c in self.products]
        if codes and len(known) != 1 or len(codes) > 1:
            flags.append("ridgeline_code_unclear" if known else "ridgeline_code_not_found")
            return None, None, None
        if not known:
            return None, None, None
        return known[0], "ridgeline_part_number", self.check_description(known[0], words, flags, RIDGELINE_CODE)

    # 2. Competitor code
    def by_cross_reference(self, line, words, flags, notes):
        codes = {c.upper() for c in COMPETITOR_RE.findall(line.as_written)}
        if not codes:
            return None, None, None
        rows = [r for c in codes for r in self.cross.get(c, [])]
        parts = {r["ridgeline_part_number"] for r in rows}
        if not rows:
            flags.append("competitor_code_not_found")
            return None, None, None
        if len(codes) > 1 or len(parts) > 1 or not parts <= self.products.keys():
            flags.append("cross_reference_unclear")
            notes.append("cross-reference points to: " + ", ".join(sorted(parts)))
            return None, None, None
        for text in {r["notes"].strip() for r in rows if r["notes"].strip()}:
            flags.append("cross_reference_note")
            notes.append(f"cross-reference note: {text}")
        part = parts.pop()
        base = CROSS_REFERENCE_CONFIRMED if words else CROSS_REFERENCE_CODE_ONLY
        return part, "cross_reference", self.check_description(part, words, flags, base)

    def check_description(self, part, words, flags, confidence):
        if specs(words) - set(self.words[part]):
            flags.append("description_conflict")
            return CONFLICT
        return confidence

    # 3. Description
    def by_description(self, line, words, flags, notes):
        if PAST_ORDER_RE.search(line.as_written):
            flags.append("refers_to_past_order")
            return None, None, None
        if not words or "cross_reference_unclear" in flags:
            return None, None, None
        wanted = specs(words)
        scored = [(fuzz.token_set_ratio(" ".join(words), " ".join(have)), part)
                  for part, have in self.words.items() if wanted <= set(have)]
        scored = [s for s in scored if s[0] >= MIN_TEXT_SCORE]
        if not scored:
            return None, None, None
        best = max(score for score, _ in scored)
        tied = [part for score, part in scored if best - score <= TIE_MARGIN]
        if len(tied) > 1 and line.unit:
            same_unit = [p for p in tied if self.products[p]["unit"] == line.unit]
            if len(same_unit) == 1:
                notes.append(f"unit {line.unit} used to choose between: {', '.join(tied)}")
                flags.append("chosen_by_unit")
                tied = same_unit
        if len(tied) > 1:
            flags.append("several_possible_parts")
            notes.append(f"{len(tied)} products fit, e.g. {', '.join(tied[:5])}")
            return None, None, None
        return tied[0], "description", round(DESCRIPTION_MAX * best / 100, 2)

    # After a match
    def replace_discontinued(self, part, flags, notes):
        product = self.products[part]
        if product["status"] == "active":
            return part
        new = self.products.get(product["replaced_by"])
        if new and new["status"] == "active":
            flags.append("discontinued_replaced")
            notes.append(f"{part} is discontinued; replaced by {new['part_number']}")
            return new["part_number"]
        flags.append("discontinued")
        return part

    def check_unit(self, unit, part, method, flags, notes):
        if not part:
            return unit
        product = self.products[part]
        if unit is None and "unit_unknown" in flags and method in ("ridgeline_part_number", "cross_reference"):
            flags[flags.index("unit_unknown")] = "unit_from_catalog"
            return product["unit"]
        described = {unit_code(w) for w in self.words[part]}  # "5 gallon pail" is sold as EA
        if unit and unit != product["unit"] and not (product["unit"] == "EA" and unit in described):
            flags.append("unit_differs_from_catalog")
            notes.append(f"catalog unit is {product['unit']}")
        return unit
