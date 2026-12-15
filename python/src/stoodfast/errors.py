"""Errors of the Stoodfast action layer. Each carries a machine-readable code."""
from __future__ import annotations


class StoodfastError(Exception):
    """Base error. ``code`` is one of the spec's error codes."""

    code = "unavailable"

    def __init__(self, message: str, hint: str = "", **details):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details

    def to_dict(self) -> dict:
        out = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        if self.details:
            out["details"] = self.details
        return out


class InvalidInput(StoodfastError):
    code = "invalid_input"


class NotFound(StoodfastError):
    code = "not_found"


class Refused(StoodfastError):
    """The request was understood and deliberately not carried out."""

    code = "refused"


class UnsafeFormula(Refused):
    """A pure form used syntax or a name outside the whitelist."""


class Unavailable(StoodfastError):
    code = "unavailable"


class NeedsMpmath(StoodfastError):
    code = "needs_mpmath"


class EvaluationTimeout(StoodfastError):
    code = "timeout"


class EvaluationFailed(StoodfastError):
    code = "evaluation_failed"


class NotProvable(Exception):
    """Internal: the ball-arithmetic evaluator has no rigorous evaluation of this form at these inputs. The message
    says why. It never leaves the action layer: the caller falls back to mpmath, or refuses."""
