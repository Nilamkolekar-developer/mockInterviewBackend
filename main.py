from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import models  # noqa: F401  (loads the tables)
from app.core.config import settings
from app.core.database import Base, engine
from app.core.upgrade import upgrade_database
from app.routers import admin, auth, candidate, interviewer, notifications, payments
from app.services.notify import start_worker

Base.metadata.create_all(engine)
upgrade_database(engine)

@asynccontextmanager
async def lifespan(_: FastAPI):
    stop = start_worker()
    yield
    stop.set()


app = FastAPI(title="Mock Interview API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def simple_error(request: Request, error: RequestValidationError):
    """One short message in place of a long list, so the app can show it."""
    first = error.errors()[0]
    field = str(first["loc"][-1]).replace("_", " ").capitalize()
    message = first["msg"].removeprefix("Value error, ")
    return JSONResponse({"detail": f"{field}: {message}"}, status_code=422)


for part in (auth, candidate, interviewer, admin, notifications, payments):
    app.include_router(part.router)


@app.get("/", tags=["Server"])
def server_ok():
    return {"status": "ok"}