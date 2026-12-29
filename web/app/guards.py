"""Small request guards shared by the API modules.

The app's protection against cross-site form posts is that every call which
changes something must be JSON: a browser form cannot send that content type
to another site without the site's permission. `json_only` is that rule, used
either as a route dependency (`dependencies=[Depends(json_only)]`) or called
at the top of a handler; `Nothing` lets a DELETE carry an empty JSON body so
it follows the same rule.
"""
from fastapi import HTTPException, Request
from pydantic import BaseModel


def json_only(request: Request) -> None:
    """415 unless the request says its body is JSON."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")


class Nothing(BaseModel):
    """Empty JSON body ({}), so DELETE follows the JSON-only rule as well."""
