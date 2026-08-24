from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


class BuildingPolicy(BaseModel):
    direct_forward: bool = False
    code_length: int = Field(default=4, ge=1, le=12)
    concierge_code: str = "0000"
    unlock_digit: str = "9"
    talk_digit: str = "1"
    ring_timeout: int = Field(default=15, ge=5, le=120)
    gather_timeout: int = Field(default=8, ge=2, le=60)
    max_failed_codes: int = Field(default=3, ge=1, le=20)
    max_failed_codes_per_hour: int = Field(default=30, ge=1, le=10000)
    unlock_duration_ms: int = Field(default=5000, ge=250, le=30000)

    @field_validator("unlock_digit", "talk_digit")
    @classmethod
    def require_single_digit(cls, value: str) -> str:
        if len(value) != 1 or not value.isdigit():
            raise ValueError("must be one DTMF digit")
        return value

    @model_validator(mode="after")
    def validate_policy(self):
        if self.unlock_digit == self.talk_digit:
            raise ValueError("unlock_digit and talk_digit must differ")
        if len(self.concierge_code) != self.code_length or not self.concierge_code.isdigit():
            raise ValueError("concierge_code must be numeric and match code_length")
        return self


def load_policy(raw: dict[str, Any] | None) -> BuildingPolicy:
    return BuildingPolicy.model_validate(raw or {})
