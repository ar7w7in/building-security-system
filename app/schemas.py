from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.policy import BuildingPolicy


def require_e164(value: str) -> str:
    if not value.startswith("+") or not value[1:].isdigit() or not 8 <= len(value) <= 16:
        raise ValueError("phone number must use E.164 format")
    return value


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class BuildingCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    twilio_number: str
    concierge_number: str | None = None
    policy: BuildingPolicy = Field(default_factory=BuildingPolicy)
    address: str | None = None

    _twilio_e164 = field_validator("twilio_number")(require_e164)
    _concierge_e164 = field_validator("concierge_number")(lambda v: require_e164(v) if v else v)


class BuildingUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    twilio_number: str | None = None
    concierge_number: str | None = None
    policy: BuildingPolicy | None = None
    address: str | None = None

    _twilio_e164 = field_validator("twilio_number")(lambda v: require_e164(v) if v else v)
    _concierge_e164 = field_validator("concierge_number")(lambda v: require_e164(v) if v else v)


class BuildingRead(ORMModel):
    id: int
    name: str
    twilio_number: str
    concierge_number: str | None
    policy: dict[str, Any]
    address: str | None


class UnitCreate(BaseModel):
    building_id: int
    label: str = Field(min_length=1, max_length=64)
    buzzer_code: str = Field(pattern=r"^\d+$")
    grants: list[str] = Field(default_factory=list)


class UnitUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=64)
    buzzer_code: str | None = Field(default=None, pattern=r"^\d+$")
    grants: list[str] | None = None


class UnitRead(ORMModel):
    id: int
    building_id: int
    label: str
    buzzer_code: str
    grants: list[str]


class ResidentCreate(BaseModel):
    unit_id: int
    name: str = Field(min_length=1, max_length=200)
    phone_number: str
    call_priority: int = Field(ge=1)
    active: bool = True

    _phone_e164 = field_validator("phone_number")(require_e164)


class ResidentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    phone_number: str | None = None
    call_priority: int | None = Field(default=None, ge=1)
    active: bool | None = None

    _phone_e164 = field_validator("phone_number")(lambda v: require_e164(v) if v else v)


class ResidentRead(ORMModel):
    id: int
    unit_id: int
    name: str
    phone_number: str
    call_priority: int
    active: bool
