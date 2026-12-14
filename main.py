"""Punto de entrada de la API de Moprocor."""

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from api.deps import get_current_user
from api.routes.auth_router import router as auth_router
from api.routes.box_router import router as box_router
from api.routes.program_planning_router import router as program_planning_router
from api.routes.purchase_router import router as purchase_router
from api.routes.selection_router import router as selection_router
from api.routes.sheet_router import router as sheet_router
from config.logging import log_config, logger
from config.database import check_db, close_db
from config.settings import settings


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if len(settings.jwt_secret) < 32:
        raise RuntimeError(
            "JWT_SECRET no está configurado o es muy corto (mínimo 32 caracteres). "
            "Genera uno con: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    await check_db()
    yield
    await close_db()


def create_application() -> FastAPI:
    application = FastAPI(
        title="Moprocor API",
        description="API de programación de la corrugadora (Arapack)",
        version="3.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @application.exception_handler(IntegrityError)
    async def integrity(_request: Request, exc: IntegrityError):
        # La base de datos rechazó el cambio (duplicado o referencia a algo que no existe).
        logger.warning("Integridad: %s", exc.orig)
        return JSONResponse(
            status_code=409,
            content={"detail": "El cambio contradice datos existentes (duplicado o referencia inválida)"},
        )

    @application.exception_handler(Exception)
    async def unhandled(_request: Request, exc: Exception):
        # No se expone el detalle interno al cliente; queda en el log.
        logger.exception("Error no controlado: %s", exc)
        return JSONResponse(status_code=500, content={"detail": "Error interno del servidor"})

    @application.get("/", tags=["Health"])
    async def root():
        return {"message": "Backend is up and running!"}

    protected = [Depends(get_current_user)]
    application.include_router(auth_router, prefix="/auth", tags=["Auth"])
    application.include_router(box_router, prefix="/boxes", tags=["Boxes"], dependencies=protected)
    application.include_router(sheet_router, prefix="/sheets", tags=["Sheets"], dependencies=protected)
    application.include_router(
        purchase_router, prefix="/purchases", tags=["Purchases"], dependencies=protected
    )
    application.include_router(
        program_planning_router, prefix="/program", tags=["Program Planning"], dependencies=protected
    )
    application.include_router(
        selection_router, prefix="/selections", tags=["Selections"], dependencies=protected
    )
    return application


app = create_application()

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        log_config=log_config,
        log_level=logging.INFO,
    )
