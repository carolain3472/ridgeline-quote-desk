"""Pydantic models: the saved JSON format and the answer we accept from Claude."""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

# The review threshold. Change it here only.
THRESHOLD = 0.90

MatchMethod = Literal["ridgeline_part_number", "cross_reference", "description", "llm"]


def must_review(part, confidence, flags):
    """Review when there is no match, any flag, or a score below the threshold."""
    return part is None or bool(flags) or confidence is None or confidence < THRESHOLD


class StrictModel(BaseModel):
    # No unknown keys, no silent conversions ("20" is not 20), no NaN or infinity.
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Line(StrictModel):
    line: int = Field(ge=1)
    as_written: str = Field(min_length=1)
    quantity: Optional[int | float]
    unit: Optional[str]
    ridgeline_part_number: Optional[str]
    match_method: Optional[MatchMethod]
    confidence: Optional[float] = Field(ge=0, le=1)
    needs_review: bool
    flags: list[str]
    note: Optional[str] = None
    # Later changes in an email chain. Used for matching, never written to the JSON.
    changes: list[str] = Field(default_factory=list, exclude=True)

    @model_validator(mode="after")
    def check_line(self):
        if self.quantity is not None and self.quantity <= 0:
            raise ValueError("quantity must be greater than 0")
        unknown = [f for f in ("quantity", "unit", "ridgeline_part_number") if getattr(self, f) is None]
        if unknown and not self.flags:
            raise ValueError(f"{', '.join(unknown)} is null but the line has no flag")
        if {"stub", "validation_failed"} & set(self.flags) and not (self.needs_review and self.note):
            raise ValueError("a stub or failed line needs needs_review=true and a note")
        if len({v is None for v in (self.ridgeline_part_number, self.match_method, self.confidence)}) > 1:
            raise ValueError("part number, match_method and confidence must be all set or all null")
        if self.needs_review != must_review(self.ridgeline_part_number, self.confidence, self.flags):
            raise ValueError("needs_review does not follow the review rule")
        return self


class Draft(StrictModel):
    rfq_id: str = Field(min_length=1)
    customer_id: Optional[str]
    customer_name: Optional[str]
    lines: list[Line] = Field(min_length=1)
    non_item_rows: list[str]

    @model_validator(mode="after")
    def check_sequence(self):
        if [l.line for l in self.lines] != list(range(1, len(self.lines) + 1)):
            raise ValueError("lines must be numbered 1, 2, 3...")
        return self


class EmailLine(StrictModel):
    """One requested item, as Claude returns it. Text fields are exact copies from the email."""

    as_written: str = Field(min_length=1, description="The item line copied exactly, without the leading bullet")
    quantity: Optional[int | float] = Field(description="Final quantity, or null if no exact number is stated")
    unit: Optional[str] = Field(description="Unit word copied exactly from the email, or null")
    change_quotes: list[str] = Field(description="Exact later sentences that change this item, or an empty list")


class EmailAnswer(StrictModel):
    lines: list[EmailLine] = Field(min_length=1)
