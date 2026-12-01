# Author: benoitmarsot

from http import HTTPStatus

from fastapi import Request
from fastapi.responses import JSONResponse


class Problem(Exception):
    def __init__(
        self, status: int, code: str, detail: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.headers = headers


def problem_response(
    request: Request,
    problem: Problem,
    field_errors: list[dict[str, str]] | None = None,
) -> JSONResponse:
    content = {
        "type": "about:blank",
        "title": HTTPStatus(problem.status).phrase,
        "status": problem.status,
        "detail": str(problem),
        "instance": request.url.path,
        "code": problem.code,
        "request_id": request.state.request_id,
    }
    if field_errors is not None:
        content["field_errors"] = field_errors
    return JSONResponse(
        content, status_code=problem.status, headers=problem.headers,
        media_type="application/problem+json",
    )
