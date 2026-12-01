from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.balance import router as balance_router
from app.api.v1.clients import router as clients_router
from app.api.v1.counterparties import router as counterparties_router
from app.api.v1.document_creation import router as document_creation_router
from app.api.v1.document_signing import router as document_signing_router
from app.api.v1.document_update import router as document_update_router
from app.api.v1.documents import router as documents_router
from app.core.config import settings
from app.core.errors import install_error_handlers
from app.db.database import engine
from app.db.tables import Base


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Create missing tables on startup (fine for local/dev SQLite setups).
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)

install_error_handlers(app)
app.include_router(balance_router, prefix="/api/v1")
app.include_router(clients_router, prefix="/api/v1")
app.include_router(counterparties_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(document_creation_router, prefix="/api/v1")
app.include_router(document_update_router, prefix="/api/v1")
app.include_router(document_signing_router, prefix="/api/v1")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root() -> dict[str, str]:
    return {"message": f"Welcome to {settings.app_name}"}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
