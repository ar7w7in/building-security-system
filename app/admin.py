import secrets
from collections.abc import Callable
from typing import Annotated, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import get_db
from app.models import Building, Resident, Unit
from app.policy import load_policy
from app.schemas import (
    BuildingCreate,
    BuildingRead,
    BuildingUpdate,
    ResidentCreate,
    ResidentRead,
    ResidentUpdate,
    UnitCreate,
    UnitRead,
    UnitUpdate,
)

router = APIRouter(prefix="/admin", tags=["admin"])
ModelT = TypeVar("ModelT")


def admin_guard(settings: Settings) -> Callable:
    def verify(x_admin_key: Annotated[str | None, Header()] = None) -> None:
        if not settings.admin_api_key:
            raise HTTPException(status_code=503, detail="Admin API is not configured")
        if not x_admin_key or not secrets.compare_digest(x_admin_key, settings.admin_api_key):
            raise HTTPException(status_code=401, detail="Invalid admin API key")

    return verify


def _get(db: Session, model: type[ModelT], object_id: int) -> ModelT:
    value = db.get(model, object_id)
    if value is None:
        raise HTTPException(status_code=404, detail=f"{model.__name__} not found")
    return value


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Conflicting or invalid record") from exc


@router.get("/buildings", response_model=list[BuildingRead])
def list_buildings(db: Session = Depends(get_db)):
    return db.scalars(select(Building).order_by(Building.id)).all()


@router.post("/buildings", response_model=BuildingRead, status_code=status.HTTP_201_CREATED)
def create_building(data: BuildingCreate, db: Session = Depends(get_db)):
    building = Building(**data.model_dump(mode="json"))
    db.add(building)
    _commit(db)
    db.refresh(building)
    return building


@router.patch("/buildings/{building_id}", response_model=BuildingRead)
def update_building(building_id: int, data: BuildingUpdate, db: Session = Depends(get_db)):
    building = _get(db, Building, building_id)
    for key, value in data.model_dump(exclude_unset=True, mode="json").items():
        setattr(building, key, value)
    _commit(db)
    db.refresh(building)
    return building


@router.delete("/buildings/{building_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_building(building_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Building, building_id))
    _commit(db)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/units", response_model=list[UnitRead])
def list_units(building_id: int | None = None, db: Session = Depends(get_db)):
    query = select(Unit).order_by(Unit.building_id, Unit.label)
    if building_id is not None:
        query = query.where(Unit.building_id == building_id)
    return db.scalars(query).all()


def _validate_unit_code(building: Building, code: str) -> None:
    policy = load_policy(building.policy)
    if len(code) != policy.code_length:
        raise HTTPException(status_code=422, detail="Buzzer code length does not match policy")
    if code == policy.concierge_code:
        raise HTTPException(status_code=422, detail="Buzzer code conflicts with concierge code")


@router.post("/units", response_model=UnitRead, status_code=status.HTTP_201_CREATED)
def create_unit(data: UnitCreate, db: Session = Depends(get_db)):
    building = _get(db, Building, data.building_id)
    _validate_unit_code(building, data.buzzer_code)
    unit = Unit(**data.model_dump())
    db.add(unit)
    _commit(db)
    db.refresh(unit)
    return unit


@router.patch("/units/{unit_id}", response_model=UnitRead)
def update_unit(unit_id: int, data: UnitUpdate, db: Session = Depends(get_db)):
    unit = _get(db, Unit, unit_id)
    values = data.model_dump(exclude_unset=True)
    if values.get("buzzer_code"):
        _validate_unit_code(_get(db, Building, unit.building_id), values["buzzer_code"])
    for key, value in values.items():
        setattr(unit, key, value)
    _commit(db)
    db.refresh(unit)
    return unit


@router.delete("/units/{unit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_unit(unit_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Unit, unit_id))
    _commit(db)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/residents", response_model=list[ResidentRead])
def list_residents(unit_id: int | None = None, db: Session = Depends(get_db)):
    query = select(Resident).order_by(Resident.unit_id, Resident.call_priority)
    if unit_id is not None:
        query = query.where(Resident.unit_id == unit_id)
    return db.scalars(query).all()


@router.post("/residents", response_model=ResidentRead, status_code=status.HTTP_201_CREATED)
def create_resident(data: ResidentCreate, db: Session = Depends(get_db)):
    _get(db, Unit, data.unit_id)
    resident = Resident(**data.model_dump())
    db.add(resident)
    _commit(db)
    db.refresh(resident)
    return resident


@router.patch("/residents/{resident_id}", response_model=ResidentRead)
def update_resident(resident_id: int, data: ResidentUpdate, db: Session = Depends(get_db)):
    resident = _get(db, Resident, resident_id)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(resident, key, value)
    _commit(db)
    db.refresh(resident)
    return resident


@router.delete("/residents/{resident_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resident(resident_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Resident, resident_id))
    _commit(db)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
