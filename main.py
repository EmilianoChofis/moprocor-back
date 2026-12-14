"""Punto de entrada de la API de Moprocor."""

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from api.deps import get_current_user
from api.routes import auth_router, box_router, program_planning_router, purchase_router
from api.routes import selection_router, sheet_router
from config.database import check_db, close_db
from config.logging import log_config, logger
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

    @application.get("/v1/health", tags=["Health"])
    async def health():
        return {"status": "ok"}

    protected = [Depends(get_current_user)]
    v1 = "/v1"
    application.include_router(auth_router.router, prefix=f"{v1}/auth", tags=["Auth"])
    application.include_router(auth_router.users, prefix=f"{v1}/users", tags=["Users"])
    application.include_router(auth_router.audit_log, prefix=f"{v1}/audit", tags=["Audit"])
    for router, path, tag in (
        (box_router.router, "boxes", "Boxes"),
        (sheet_router.router, "sheets", "Sheets"),
        (purchase_router.router, "orders", "Orders"),
        (program_planning_router.programs, "programs", "Programs"),
        (program_planning_router.runs, "runs", "Programs"),
        (selection_router.router, "selections", "Selections"),
    ):
        application.include_router(router, prefix=f"{v1}/{path}", tags=[tag],
                                   dependencies=protected)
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
