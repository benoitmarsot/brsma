# Author: benoitmarsot

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.routing import Route

from accounts.controller import router as accounts_router
from accounts.controller import households_router
from ai.chat import router as chat_router
from ai.controller import router as assistant_router
from api_errors import Problem, problem_response
from ledger.controller import router as ledger_router
from mcp_server.server import build_mcp_server
from portfolio.catalog_controller import router as catalog_router
from portfolio.config_controller import router as portfolio_config_router
from portfolio.orders_controller import router as orders_router
from portfolio.valuation_controller import router as valuation_router


_mcp = build_mcp_server()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    if _mcp is None:
        yield
    else:
        async with _mcp.session_manager.run():
            yield


app = FastAPI(title="SMA API", version="1.0", lifespan=lifespan)
app.include_router(accounts_router)
app.include_router(households_router)
app.include_router(ledger_router)
app.include_router(catalog_router)
app.include_router(portfolio_config_router)
app.include_router(orders_router)
app.include_router(valuation_router)
app.include_router(assistant_router)
app.include_router(chat_router)
if _mcp is not None:
    mcp_app = _mcp.streamable_http_app()
    app.router.routes.extend([
        Route("/mcp", mcp_app),
        Route("/.well-known/oauth-protected-resource/mcp", mcp_app),
    ])


@app.middleware("http")
async def identify_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    if request.url.path == "/mcp" or request.url.path.startswith("/api/v1/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(Problem)
async def handle_problem(request: Request, exc: Problem) -> Response:
    return problem_response(request, exc)


@app.exception_handler(HTTPException)
async def handle_http_error(request: Request, exc: HTTPException) -> Response:
    return problem_response(
        request, Problem(exc.status_code, "HTTP_ERROR", str(exc.detail), exc.headers)
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
    # Do not echo request inputs in validation errors.
    field_errors = [
        {"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
        for error in exc.errors()
    ]
    return problem_response(
        request, Problem(422, "INVALID_REQUEST", "Request validation failed."), field_errors
    )


@app.exception_handler(OperationalError)
async def handle_database_error(request: Request, _exc: OperationalError) -> Response:
    return problem_response(
        request, Problem(503, "DATABASE_UNAVAILABLE", "The database is temporarily unavailable.")
    )