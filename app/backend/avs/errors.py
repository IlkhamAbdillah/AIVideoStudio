"""One error type for everything a user can be told about."""

from __future__ import annotations


class StudioError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 400, hint: str | None = None, details=None):
        super().__init__(message)
        self.code, self.message, self.status, self.hint, self.details = code, message, status, hint, details

    def body(self) -> dict:
        out = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        if self.details is not None:
            out["details"] = self.details
        return {"error": out}


def not_found(what: str) -> StudioError:
    return StudioError("not_found", f"{what} was not found.", status=404)


def conflict(message: str, hint: str | None = None, code: str = "conflict") -> StudioError:
    return StudioError(code, message, status=409, hint=hint)


def invalid(message: str, hint: str | None = None, code: str = "invalid_request") -> StudioError:
    return StudioError(code, message, status=422, hint=hint)
