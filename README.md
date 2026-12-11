# Ridgeline Quote Desk
## Repository
## How to Run
## Approach
## Evaluation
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
