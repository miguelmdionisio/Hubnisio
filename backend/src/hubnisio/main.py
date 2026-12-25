"""HTTP API entrypoint: `uvicorn hubnisio.main:app`."""

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError

from hubnisio.core.auth import check_auth_config, get_principal
from hubnisio.core.auth_api import public_router as sign_in_router
from hubnisio.core.auth_api import router as auth_router
from hubnisio.core.push_api import router as push_router
from hubnisio.core.routes import router as core_router
from hubnisio.core.security import OriginCheck
from hubnisio.core.settings import get_settings, is_development
from hubnisio.finance.api import router as finance_router
from hubnisio.finance.budgets_api import router as budgets_router
from hubnisio.finance.insights_api import router as insights_router
from hubnisio.finance.investments_api import router as investments_router
from hubnisio.finance.keys_api import router as keys_router
from hubnisio.finance.organize_api import router as organize_router
from hubnisio.finance.recurring_api import router as recurring_router
from hubnisio.finance.splits_api import router as splits_router
from hubnisio.finance.transactions_api import router as transactions_router
from hubnisio.health.activities_api import router as activities_router
from hubnisio.health.api import router as health_router
from hubnisio.health.body_api import router as body_router
from hubnisio.health.linking import router as garmin_router
from hubnisio.health.performance_api import router as performance_router
from hubnisio.health.recovery_api import router as recovery_router
from hubnisio.health.sleep_api import router as sleep_router
from hubnisio.health.today_api import router as today_router
from hubnisio.health.training_api import router as training_router
from hubnisio.jobs import app as job_app
from hubnisio.people import router as people_router


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    check_auth_config(get_settings())
    # The API defers jobs (e.g. a bank's first sync), so it needs the queue open.
    async with job_app.open_async():
        yield


# The API's docs pages are for development only.
_docs = is_development()
app = FastAPI(
    title="Hubnisio",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)
app.add_middleware(OriginCheck)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's own reply, without echoing what was sent: it can hold a key."""
    detail = [{name: error[name] for name in ("type", "loc", "msg")} for error in exc.errors()]
    return JSONResponse({"detail": detail}, status.HTTP_422_UNPROCESSABLE_CONTENT)


@app.exception_handler(DataError)
async def unusable_value(_request: Request, _exc: DataError) -> JSONResponse:
    """What Postgres can't hold: a NUL character, or a number out of range. An error page would
    also close the connection the web server shares between visitors."""
    detail = "That has a value the hub can't use."
    return JSONResponse({"detail": detail}, status.HTTP_422_UNPROCESSABLE_CONTENT)


DATE = re.compile(r"(\d{4})-\d{2}-\d{2}")


async def check_dates(request: Request) -> None:
    """Pages count days and months around the dates they're asked for, which overflows at the
    ends of the calendar."""
    for value in request.query_params.values():
        found = DATE.fullmatch(value)
        if found and not 1900 <= int(found[1]) <= 2200:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That date is out of range.")


# Reachable without signing in: the health check, sign-in and enrolment. Nothing else.
PUBLIC_ROUTERS = (core_router, sign_in_router)
# Every other router, by domain: each needs a signed-in member, whatever its endpoints ask for.
# A new one (e.g. health/sleep_api.py) is added here, nowhere else.
ROUTERS = (
    auth_router,
    push_router,
    people_router,
    # Finance
    finance_router,
    keys_router,
    transactions_router,
    splits_router,
    organize_router,
    insights_router,
    investments_router,
    budgets_router,
    recurring_router,
    # Health
    health_router,
    garmin_router,
    activities_router,
    body_router,
    recovery_router,
    sleep_router,
    training_router,
    performance_router,
    today_router,
)
for router in PUBLIC_ROUTERS:
    app.include_router(router, prefix="/api")
for router in ROUTERS:
    app.include_router(
        router, prefix="/api", dependencies=[Depends(get_principal), Depends(check_dates)]
    )
