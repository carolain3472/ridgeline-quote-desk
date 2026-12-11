# Ridgeline Quote Desk

Reads requests for quotation (RFQs) that arrive as emails, PDFs, spreadsheets and photos, and turns each one into a JSON draft with Ridgeline part numbers. Anything uncertain is marked for a specialist to review. It never outputs prices.

## Repository

https://github.com/carolain3472/ridgeline-quote-desk

| Path | Purpose |
|---|---|
| `pipeline.py` | Runs every RFQ and saves the validated drafts |
| `extract.py` | Reads tables with code and emails with Claude |
| `matching.py` | Finds the Ridgeline part for each line |
| `models.py` | Pydantic models, the review threshold and the review rule |
| `evaluate.py` | Scores RFQs 01 to 03; the only script that reads `answer_key/` |
| `outputs/` | One JSON draft per RFQ |
| `evaluation/results.json` | Latest scores |
| `.chat-history/` | Log of the work done with the AI assistant |

## How to Run

Developed with Python 3.14. From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
pip install anthropic==2.19.0 openpyxl==3.1.5 pdfplumber==0.11.11 pydantic==2.14.4 python-dotenv==1.2.4 RapidFuzz==3.14.7
cp .env.example .env
```

Fill in `.env`. It is ignored by git, so the key stays local.

- `ANTHROPIC_API_KEY`: your Claude API key
- `LLM_MODEL`: the Claude model to use. The current results use `claude-haiku-5-5`.

Then run:

```bash
python pipeline.py   # reads rfqs/, writes outputs/
python evaluate.py   # scores RFQs 01 to 03, writes evaluation/results.json
```

`pipeline.py` sends the text of the three email RFQs to the Claude API. If the API cannot be reached, that RFQ is not saved and the command ends with an error.

## Approach

**1. Extract**

| Input | Method |
|---|---|
| Excel and PDF tables | Code (`openpyxl`, `pdfplumber`) |
| Emails | Claude with a strict JSON schema |
| Handwritten photo (`rfq_04`) | Stub: one line marked for review. The photo is not read. |

- Claude only extracts. It never sees the catalog or chooses a part, and the email is passed to it as data, not instructions.
- Code compares each of Claude's answers with the email. It rejects text that is not in the email, missed lines, sizes used as quantities, and units that are not attached to the quantity.
- A rejected answer is retried once with the error. If it fails again, the affected lines are saved with null values and the flag `validation_failed`.
- `as_written` keeps the customer's original text. Unknown values are null with a flag, and boxes are never converted to pieces.

**2. Match, with no AI**

1. A Ridgeline code that exists in `products.csv`.
2. A competitor code in `cross_reference.csv`. Any note on that row, such as "close sub" or "pkg qty differs", sends the line to review.
3. A description search with `rapidfuzz`. Sizes, grades and materials must match exactly, because similar wording can hide a different part (`6205-2RS` and `6205-ZZ`). If several parts still fit, none is chosen unless the customer's unit leaves only one, and the line goes to review.

Discontinued parts are replaced with the part named in the catalog and sent to review.

**3. Decide what needs review**

A line needs review if it has no match, has any flag, or scores below the threshold of 0.90 (`THRESHOLD` in `models.py`). Every draft is validated again just before it is saved.

In the current run, 24 of 29 lines have a part and 17 need review.

## Evaluation

Scores for RFQs 01 to 03 at a threshold of 0.90:

| RFQ | Extraction accuracy | Match precision | Match recall | Review rate |
|---|---|---|---|---|
| 01 | 80.0% | 100% | 100% | 60.0% |
| 02 | 100% | 100% | 100% | 33.3% |
| 03 | 87.5% | 100% | 100% | 37.5% |
| **Total** | **89.5%** (17 of 19) | **100%** | **100%** | **42.1%** |

- **Extraction accuracy:** lines with the correct quantity and unit. Missing and extra lines count as wrong.
- **Match precision and recall:** 17 true positives, 0 false positives, 0 false negatives. A line with no part in both the output and the key is not counted as a true positive.
- **Lines without review:** the part is correct in 11 of 11. Part, quantity and unit are all correct in 10 of 11.

**Known errors**

- RFQ 01, line 2: the unit is null because the customer gave none. The line is in review.
- RFQ 03, line 6: the unit is the customer's `PAIL`, while the catalog uses `EA`. The line is **not** in review, so this error would go unnoticed.

**Limits**

- 19 lines is a small sample, and the rules were written after reading these RFQs. Expect lower scores on new ones.
- RFQs 04 to 06 are not scored. They include the photo stub and the two least structured emails.
- Confidence scores are set by hand and are not probabilities. Every match in the scored RFQs is at 0.95 or higher, so these results do not show whether 0.90 is the right threshold.

## Production

This is a proposed design; nothing here is deployed. Today the pipeline runs locally on files in `rfqs/`, and photos are a stub. The inbox, the stored originals, the vision model, the review screen and the pricing connection still need to be built.

```mermaid
flowchart TD
    inbox[Email inbox] --> store[(Store original)]
    store --> router{Router by file type}
    router -->|PDF tables and Excel| code[Code]
    router -->|Email text| claude[Claude]
    router -->|Photos| vision[Vision model]
    code --> validate[Validate schema]
    claude --> validate
    vision --> validate
    validate --> match[Match parts]
    match --> draft[Draft]
    draft --> review[Specialist review]
    review --> pricing[Pricing system]
```

**Failures and new formats**

- If a model answer fails validation, retry once with the error message. If it fails again, the affected lines go to review with null values and the flag `validation_failed`.
- If a file type or table layout is not recognized, send the original to a specialist instead of guessing.
- Originals are stored first, so any RFQ can be run again after a fix.

**Monitoring and alerts**

- Track, per customer and file type: lines sent to review, validation failures, unmatched parts and processing time.
- Alert when an RFQ is stuck or not saved, or when validation failures or review rates rise suddenly.
- Check a sample of lines that were not flagged, because a confident wrong match raises no alert.

**Cost and latency**

- Tables and part matching use plain code, so model calls are only needed for emails and photos.
- Each email takes one model call, or two if the first answer fails validation. Log tokens and time per RFQ.
- Process RFQs in a background queue, so a slow model call does not block the others.

**Reviewer corrections**

- Save each correction with the original text, the draft value, the final value and the reason.
- Turn confirmed corrections into new test cases, and into cross-reference entries once a specialist approves them.
- Use them to adjust the review threshold. The current 0.90 and the confidence scores are starting values set by hand.

**Two more weeks**

- Week 1: replace the photo stub with a vision model, using the same validation, and test on more real RFQs.
- Week 2: build a simple review screen that shows the original next to the draft and saves corrections.
- Then run it alongside the current manual process and compare results before connecting the pricing system.
