"""User preferences kept in the database, validated on write."""
from __future__ import annotations

import json

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from ..os_models import AppSetting


class Protected(BaseModel):
    """A daily or weekly window the planner may never use."""
    name: str = Field(max_length=60)
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[int] = Field(default=[0, 1, 2, 3, 4, 5, 6])

    @field_validator("days")
    @classmethod
    def _days(cls, v):
        if any(d not in range(7) for d in v):
            raise ValueError("days are 0 (Monday) to 6 (Sunday)")
        return v

    @model_validator(mode="after")
    def _order(self):
        if self.end <= self.start:
            raise ValueError("a protected window must end after it starts, on the same day")
        return self


class ClassBand(BaseModel):
    name: str
    minimum: float = Field(ge=0, le=100)


class Preferences(BaseModel):
    day_start: int = Field(default=8, ge=0, le=23)
    day_end: int = Field(default=22, ge=1, le=24)
    protected: list[Protected] = [
        Protected(name="Lunch", start="12:30", end="13:15"),
        Protected(name="Dinner", start="18:00", end="18:45"),
    ]
    max_block_minutes: int = Field(default=60, ge=25, le=180)
    break_minutes: int = Field(default=15, ge=0, le=60)
    daily_focus_minutes: int = Field(default=300, ge=30, le=720)
    horizon_days: int = Field(default=14, ge=1, le=28)
    preferred_period: str = Field(default="none", pattern="^(none|morning|afternoon|evening)$")
    quiet_start: int = Field(default=21, ge=0, le=23)
    quiet_end: int = Field(default=8, ge=0, le=23)
    nudges_enabled: bool = True
    nudges_per_day: int = Field(default=4, ge=0, le=20)
    # University rules are never assumed. Both stay empty until you enter them.
    classification_bands: list[ClassBand] = []
    study_year_weights: dict[str, float] = {}

    @model_validator(mode="after")
    def _window(self):
        if self.day_end <= self.day_start:
            raise ValueError("day_end must be after day_start")
        return self


def load(db: Session) -> Preferences:
    row = db.get(AppSetting, "preferences")
    return Preferences.model_validate_json(row.value_json) if row else Preferences()


def save(db: Session, changes: dict) -> Preferences:
    prefs = Preferences.model_validate({**load(db).model_dump(), **changes})
    row = db.get(AppSetting, "preferences") or AppSetting(key="preferences")
    row.value_json = json.dumps(prefs.model_dump())
    db.add(row)
    db.commit()
    return prefs
