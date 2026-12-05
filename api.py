
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.auth.routes import router as auth_router
from app.core.config import settings
from app.core.logging_config import setup_logging
from app.database.db import initialize_database
from app.database.session import dispose_db_engines, get_checkpointer
from app.graph.workflow import build_graph


@asynccontextmanager
async def lifespan(app: FastAPI):

    setup_logging(enable_file_logging=False)
    settings.validate()
    if settings.is_sqlite:
        initialize_database()

    try:
        checkpointer_ctx = (
            get_checkpointer(setup_postgres=True)
            if getattr(settings, "POSTGRES_CHECKPOINT_SETUP", False)
            else get_checkpointer()
        )
        with checkpointer_ctx as checkpointer:
            app.state.graph = build_graph(checkpointer)

            yield
    finally:
        dispose_db_engines()
        print("Chatbot API shutting down...")


app = FastAPI(
    title="Agentic AI Chatbot API",
    version="1.0.0",
    lifespan=lifespan
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
    expose_headers=["X-CSRF-Token"],
)


@app.get("/health")
def health_check():
    """Lightweight readiness endpoint without exposing internal details."""
    return {"status": "ok"}


app.include_router(auth_router)
app.include_router(router)
