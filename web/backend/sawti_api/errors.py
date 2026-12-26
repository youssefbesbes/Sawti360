"""
Errors of the API, always JSON: {"error": "CODE", "message": "Phrase en français pour l'interface."}.
Codes and statuses are listed in docs/backend/API.md § 1. Request bodies are validated with pydantic;
the first problem becomes one readable French sentence (400 REQUETE_INVALIDE).
"""

from __future__ import annotations

import json
from typing import Any, Mapping, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = dict(extra or {})

    def body(self) -> dict[str, Any]:
        return {"error": self.code, "message": self.message, **self.extra}


def bad_request(message: str) -> ApiError:
    return ApiError(400, "REQUETE_INVALIDE", message)


def unauthorized(message: str = "Connexion requise.") -> ApiError:
    return ApiError(401, "NON_CONNECTE", message)


def forbidden(message: str = "Ce contenu n’appartient pas à votre compte.") -> ApiError:
    return ApiError(403, "INTERDIT", message)


def not_found(message: str = "Ressource introuvable.") -> ApiError:
    return ApiError(404, "INTROUVABLE", message)


def conflict(code: str, message: str) -> ApiError:
    return ApiError(409, code, message)


def not_configured(what: str) -> ApiError:
    return ApiError(503, "NON_CONFIGURE", f"{what} n’est pas configuré sur ce déploiement.")


def _default(o: Any) -> Any:
    from datetime import datetime
    from decimal import Decimal

    from .core.canonical import iso_ms

    if isinstance(o, datetime):
        return iso_ms(o)
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(f"Type non sérialisable : {type(o).__name__}")


def dumps(body: Any) -> str:
    from .core.passport_build import strip_unset

    return json.dumps(strip_unset(body), ensure_ascii=False, separators=(",", ":"), default=_default)


class JSON(Response):
    """JSON answer, never cached."""

    media_type = "application/json; charset=utf-8"

    def __init__(self, body: Any, status: int = 200, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(content=dumps(body), status_code=status, headers={"cache-control": "no-store", **(headers or {})})

    def render(self, content: Any) -> bytes:
        return content.encode("utf-8") if isinstance(content, str) else content


def error_response(err: ApiError) -> JSONResponse:
    return JSON(err.body(), err.status)  # type: ignore[return-value]


def no_content() -> Response:
    return Response(status_code=204, headers={"cache-control": "no-store"})


# ------------------------------------------------------------------ validation


class Model(BaseModel):
    """Request bodies: strict types (no "5" for 5), unknown keys ignored (zod's default)."""

    model_config = ConfigDict(strict=True, extra="ignore")


class StrictModel(BaseModel):
    """Same, unknown keys refused (zod .strict())."""

    model_config = ConfigDict(strict=True, extra="forbid")


def _plural(n: Any, word: str) -> str:
    return f"{n} {word}{'s' if isinstance(n, int) and n > 1 else ''}"


def _french(err: dict[str, Any]) -> str:
    t = err.get("type", "")
    ctx = err.get("ctx") or {}
    if t == "missing":
        return "est obligatoire"
    if t == "extra_forbidden":
        return "n’est pas un champ reconnu"
    if t in ("string_type", "string_sub_type"):
        return "doit être une chaîne de caractères"
    if t == "string_too_short":
        return "ne peut pas être vide" if ctx.get("min_length") == 1 else f"doit contenir au moins {_plural(ctx.get('min_length'), 'caractère')}"
    if t == "string_too_long":
        return f"doit contenir au plus {_plural(ctx.get('max_length'), 'caractère')}"
    if t == "string_pattern_mismatch":
        return "n’a pas le format attendu"
    if t in ("int_type", "int_from_float", "int_parsing"):
        return "doit être un nombre entier"
    if t in ("float_type", "float_parsing", "finite_number"):
        return "doit être un nombre"
    if t == "bool_type":
        return "doit être un booléen"
    if t in ("greater_than_equal", "greater_than"):
        return f"doit être supérieur ou égal à {ctx.get('ge', ctx.get('gt'))}"
    if t in ("less_than_equal", "less_than"):
        return f"doit être inférieur ou égal à {ctx.get('le', ctx.get('lt'))}"
    if t in ("literal_error", "enum"):
        return f"doit valoir l’une de ces valeurs : {ctx.get('expected', '')}"
    if t in ("list_type", "tuple_type"):
        return "doit être une liste"
    if t in ("dict_type", "model_type", "model_attributes_type"):
        return "doit être un objet"
    if t == "too_short":
        return f"doit contenir au moins {_plural(ctx.get('min_length'), 'élément')}"
    if t == "too_long":
        return f"doit contenir au plus {_plural(ctx.get('max_length'), 'élément')}"
    if t in ("url_parsing", "url_scheme", "url_type"):
        return "doit être une adresse web valide"
    if t == "union_tag_invalid":
        return f"doit valoir l’une de ces valeurs : {ctx.get('expected_tags', '')}"
    if t == "union_tag_not_found":
        return "est obligatoire"
    if t == "value_error":
        return str(err.get("msg", "")).removeprefix("Value error, ")
    return str(err.get("msg", "valeur invalide"))


def describe_issues(e: ValidationError) -> str:
    errors = e.errors(include_url=False)
    if not errors:
        return "Requête invalide."
    first = errors[0]
    loc = [str(p) for p in first.get("loc", ()) if not (isinstance(p, str) and p in ("licence", "jetons", "function-after", "constrained-str"))]
    path = ".".join(loc)
    msg = _french(first)
    return f"Requête invalide : « {path} » {msg}" if path else f"Requête invalide : {msg}"


M = TypeVar("M", bound=BaseModel)


async def read_json(request: Request) -> Any:
    raw = await request.body()
    try:
        return json.loads(raw) if raw.strip() else {}
    except (ValueError, UnicodeDecodeError):
        raise bad_request("Corps JSON attendu.") from None


def validate(model: type[M], data: Any) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise bad_request(describe_issues(e)) from None


async def read_body(request: Request, model: type[M]) -> M:
    """Parses the JSON body with a model; 400 REQUETE_INVALIDE otherwise."""
    return validate(model, await read_json(request))


def read_query(request: Request, model: type[M]) -> M:
    try:
        return model.model_validate(dict(request.query_params), strict=False)
    except ValidationError as e:
        raise bad_request(describe_issues(e)) from None
