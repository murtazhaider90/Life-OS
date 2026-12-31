"""User preferences kept in the database, validated on write."""
from __future__ import annotations

import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from ..config import get_settings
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
    timezone: str = Field(default_factory=lambda: get_settings().timezone, max_length=60)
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
    sleep_target_minutes: int = Field(default=480, ge=300, le=660)
    adapt_to_sleep: bool = True
    # Watching anything is off until switched on.
    watch_activity: bool = False
    phone_reminders: bool = True
    self_tuning: str = Field(default="auto", pattern="^(auto|ask|off)$")
    read_mail: bool = True
    # What it answers to when you speak, and where the weather is for. Neither is guessed.
    assistant_name: str = Field(default="Jarvis", min_length=2, max_length=24, pattern=r"^[A-Za-z][A-Za-z '\-]*$")
    home_place: str | None = Field(default=None, max_length=80)
    # University rules are never assumed. Both stay empty until you enter them.
    classification_bands: list[ClassBand] = []
    study_year_weights: dict[str, float] = {}

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v):
        try:
            return ZoneInfo(v).key
        except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
            raise ValueError("unknown timezone") from exc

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
    apply_timezone(prefs)
    return prefs


def apply_timezone(prefs: Preferences) -> None:
    """Every module reads the zone from settings, so changing it there changes it everywhere."""
    get_settings().timezone = prefs.timezone
