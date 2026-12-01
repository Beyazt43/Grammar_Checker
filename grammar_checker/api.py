"""Authenticated loopback API for correction reviews and explicit acceptance."""

import argparse
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import asdict, replace
import hmac
import json
from math import isfinite
import os
from secrets import token_bytes
from time import time
from typing import Annotated, Any, TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse

from .core import Check, EngineStatus, Suggestion, check
from .engines import Edit, LanguageTool, LocalLLM, LoopbackClient


_MAX_TEXT = 12_000
_MAX_CHECK_BODY = 192 * 1024
_MAX_APPLY_BODY = 2 * 1024 * 1024
_RECEIPT_LIFETIME = 600
_Model = TypeVar("_Model", bound=BaseModel)


class _RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CheckRequest(_RequestModel):
    text: Annotated[str, Field(min_length=1, max_length=_MAX_TEXT)]
    include_qwen: bool = False


class ApplyRequest(_RequestModel):
    receipt: Annotated[str, Field(min_length=66, max_length=_MAX_APPLY_BODY - 128 * 1024)]
    suggestion_ids: Annotated[list[Annotated[int, Field(gt=0)]], Field(max_length=_MAX_TEXT)]


async def _read_json(request: Request, model: type[_Model], limit: int) -> _Model:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json" or request.headers.get("content-encoding", "identity").lower() != "identity":
        raise HTTPException(415, "Expected application/json without compression.")
    length = request.headers.get("content-length")
    if length is not None and (not length.isdecimal() or len(length) > 12 or int(length) > limit):
        raise HTTPException(413, "Request body is too large or has an invalid length.")
    content = bytearray()
    try:
        async for chunk in request.stream():
            if len(content) + len(chunk) > limit:
                raise HTTPException(413, "Request body is too large.")
            content.extend(chunk)
        return model.model_validate_json(content)
    except (ValidationError, ClientDisconnect):
        raise HTTPException(422, "Invalid request body.") from None


def _restore_review(data: dict[str, Any]) -> Check:
    suggestions = tuple(
        Suggestion(item["id"], Edit(**item["edit"]), tuple(item["sources"]),
                   tuple(item["conflicts_with"]), item["automatic_eligible"])
        for item in data["suggestions"]
    )
    return Check(data["original_text"], data["preview"], suggestions, tuple(data["uncertainties"]),
                 tuple(data["optional_alternatives"]), tuple(EngineStatus(**s) for s in data["engines"]),
                 data["automatic_policy_version"], data["automatic_enabled"])


def create_app(languagetool, qwen=None, *, api_token: str) -> FastAPI:
    if len(api_token) < 32 or not api_token.isascii() or not all(33 <= ord(char) <= 126 for char in api_token):
        raise ValueError("GRAMMAR_API_TOKEN must contain at least 32 visible ASCII characters.")
    expected_auth = f"Bearer {api_token}".encode("ascii")
    signing_key = token_bytes(32)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"], www_redirect=False)

    @app.middleware("http")
    async def authorize(request: Request, call_next):
        header = request.headers.get("authorization", "").encode("latin-1")
        if not hmac.compare_digest(header, expected_auth):
            response = JSONResponse({"detail": "Authentication required."}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
        else:
            try:
                response = await call_next(request)
            except Exception:
                response = JSONResponse({"detail": "Local request failed."}, status_code=500)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "qwen_configured": qwen is not None}

    @app.post("/check")
    async def run_check(request: Request):
        body = await _read_json(request, CheckRequest, _MAX_CHECK_BODY)
        if not body.text.strip():
            raise HTTPException(422, "Text must contain a non-whitespace character.")
        result = await run_in_threadpool(check, body.text, languagetool, qwen if body.include_qwen else None)
        if body.include_qwen and qwen is None:
            unavailable = EngineStatus("llm", "unavailable", "Qwen is not configured.", 0.0, 0)
            result = replace(result, engines=result.engines + (unavailable,))
        review = asdict(result)
        expires_at = int(time()) + _RECEIPT_LIFETIME
        payload = json.dumps([expires_at, review], separators=(",", ":"), allow_nan=False).encode("ascii")
        if len(payload) > _MAX_APPLY_BODY // 2:
            raise HTTPException(413, "The review is too large. Check a shorter passage.")
        encoded = urlsafe_b64encode(payload)
        signature = hmac.digest(signing_key, encoded, "sha256").hex()
        return {"review": review, "receipt": f"{encoded.decode('ascii')}.{signature}", "expires_at": expires_at}

    @app.post("/apply")
    async def apply(request: Request):
        body = await _read_json(request, ApplyRequest, _MAX_APPLY_BODY)
        payload, _, signature = body.receipt.partition(".")
        if not payload.isascii() or not signature.isascii():
            raise HTTPException(409, "Review receipt is invalid or expired. Run the check again.")
        encoded = payload.encode("ascii")
        expected = hmac.digest(signing_key, encoded, "sha256").hex()
        if not hmac.compare_digest(expected, signature):
            raise HTTPException(409, "Review receipt is invalid or expired. Run the check again.")
        expires_at, review = json.loads(urlsafe_b64decode(encoded))
        if expires_at <= time():
            raise HTTPException(409, "Review receipt is invalid or expired. Run the check again.")
        try:
            preview = _restore_review(review).apply_selected(body.suggestion_ids)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return {"preview": preview}

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18765, help="API port on 127.0.0.1")
    parser.add_argument("--lt", default="http://127.0.0.1:18081", metavar="LOOPBACK_URL")
    parser.add_argument("--llm", metavar="LOOPBACK_URL")
    parser.add_argument("--model", help="model alias served at --llm")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    if bool(args.llm) != bool(args.model):
        parser.error("provide --llm and --model together")
    if not isfinite(args.timeout) or args.timeout <= 0 or not 1 <= args.port <= 65_535:
        parser.error("provide a finite positive timeout and a port from 1 to 65535")
    try:
        lt = LanguageTool(LoopbackClient(args.lt, args.timeout), "default")
        qwen = (LocalLLM(LoopbackClient(args.llm, args.timeout), args.model,
                         os.environ.get("LM_API_TOKEN"), 384) if args.llm else None)
        app = create_app(lt, qwen, api_token=os.environ.get("GRAMMAR_API_TOKEN", ""))
    except ValueError as error:
        parser.error(str(error))
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False,
                log_level="warning", limit_concurrency=32)


if __name__ == "__main__":
    main()
