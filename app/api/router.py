"""The target routes.

Mounted by the core at ``/api/plugins/lyndrix.connector.checks/``.

Rights
------
Every route needs a signed-in identity (the core's ``require_api_auth``). Writing and probing need
``targets.manage`` — checked here, exactly that permission and not ``api:write``, so that every refusal has the
contract's error body ``{error: {code, message, field?}}``. Reading is open to any signed-in user but shows only
id, name and group; the address and the rest come with ``targets.manage``.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Awaitable, Callable
from typing import Any

from core.api import ApiIdentity, APIRouter, require_api_auth
from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from ..logic.targets import TargetError, TargetService
from ..model import limits

PERM_MANAGE = f"plugin:{limits.PLUGIN_ID}:targets.manage"


def _guarded(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Turn a ``TargetError`` into the contract's error body."""

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except TargetError as exc:
            return JSONResponse(exc.body(), status_code=exc.status)

    return wrapper


def _require_manage(identity: ApiIdentity) -> None:
    if not identity.allows(PERM_MANAGE):
        raise TargetError("forbidden", "targets.manage is required", status=403)


async def _json_body(request: Request) -> Any:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limits.MAX_BODY_BYTES:
        raise TargetError("body_too_large", "the request body is too large", status=413)
    raw = bytearray()
    async for chunk in request.stream():  # never buffer more than the cap, whatever Content-Length says
        raw += chunk
        if len(raw) > limits.MAX_BODY_BYTES:
            raise TargetError("body_too_large", "the request body is too large", status=413)
    try:
        return json.loads(bytes(raw) or b"null")
    except ValueError:
        raise TargetError("invalid_json", "the request body is not valid JSON", status=400) from None


def build_router(service: TargetService) -> APIRouter:
    router = APIRouter(tags=["Online check connector"])

    @router.get("/targets")
    @_guarded
    async def list_targets(identity: ApiIdentity = Depends(require_api_auth)) -> Any:
        return {"targets": await service.list_views(manage=identity.allows(PERM_MANAGE))}

    @router.post("/targets/test")
    @_guarded
    async def test_target(request: Request, identity: ApiIdentity = Depends(require_api_auth)) -> Any:
        _require_manage(identity)
        return await service.test(await _json_body(request))

    @router.put("/targets/{target_id}")
    @_guarded
    async def put_target(target_id: str, request: Request, identity: ApiIdentity = Depends(require_api_auth)) -> Any:
        _require_manage(identity)
        created, target = await service.put(target_id, await _json_body(request))
        return JSONResponse(target, status_code=201 if created else 200)

    @router.delete("/targets/{target_id}")
    @_guarded
    async def delete_target(target_id: str, identity: ApiIdentity = Depends(require_api_auth)) -> Any:
        _require_manage(identity)
        await service.delete(target_id)
        return {"deleted": target_id}

    return router
