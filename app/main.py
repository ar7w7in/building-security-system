from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models  # noqa: F401
from app.admin import admin_guard
from app.admin import router as admin_router
from app.config import Settings, get_settings
from app.database import Base, SessionLocal, engine, get_db
from app.mqtt import MQTTService
from app.seed import seed_demo
from app.twilio_security import TwilioSignatureMiddleware
from app.voice import router as voice_router


def create_app(
    *,
    settings: Settings | None = None,
    session_factory=SessionLocal,
    database_engine=engine,
    mqtt_service=None,
) -> FastAPI:
    settings = settings or get_settings()
    mqtt_service = mqtt_service or MQTTService(settings, session_factory)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        Base.metadata.create_all(database_engine)
        if settings.seed_demo_data:
            with session_factory() as db:
                seed_demo(db)
        mqtt_service.start()
        yield
        mqtt_service.stop()

    application = FastAPI(
        title="Building Buzzer API",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.state.mqtt = mqtt_service
    application.state.session_factory = session_factory

    def app_db():
        with session_factory() as db:
            yield db

    application.dependency_overrides[get_db] = app_db
    application.include_router(voice_router)
    application.include_router(admin_router, dependencies=[Depends(admin_guard(settings))])
    application.add_middleware(
        TwilioSignatureMiddleware,
        settings=settings,
        session_factory=session_factory,
    )

    @application.get("/health")
    def health(db: Session = Depends(get_db)):
        db.execute(text("SELECT 1"))
        return {"status": "ok"}

    return application


app = create_app()
