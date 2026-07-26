"""Join-access issuance and connection checks (spec sections 12, 13.4).

Join-access is in spec 7.6's Idempotency-Key list, but 7.6 itself carves
out exactly this case: "the raw credential MUST NOT be stored in the
idempotency record... MAY mint a replacement credential... while
preserving the original business idempotency." The shared `app.core.
idempotency` helper caches the full response body verbatim, which would
violate that for a raw join token — so this endpoint deliberately doesn't
use it. Every valid repeated call (same key or not) re-validates the same
preconditions and mints a fresh, equally-valid token instead, which is
"business idempotent" without ever persisting a raw credential.
"""

from __future__ import annotations

import datetime
import uuid

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import (
    CurrentAuth,
    get_connection_check_service,
    get_join_access_service,
)
from app.modules.consultations.application.join_access_service import (
    ConnectionCheckService,
    JoinAccessService,
)
from app.modules.consultations.application.schemas import (
    ConnectionCheckOut,
    ConnectionCheckRequest,
    JoinAccessConfigurationOut,
    JoinAccessOut,
    JoinAccessRequest,
)

router = APIRouter(prefix="/consultations", tags=["Consultations"])

_JOIN_PERMISSIONS = {"CONSULTATION_JOIN_SELF", "CONSULTATION_JOIN_ASSIGNED"}


@router.post("/{consultation_id}/join-access", summary="Obtain short-lived communication access")
async def issue_join_access(
    consultation_id: uuid.UUID,
    body: JoinAccessRequest,
    auth: CurrentAuth,
    service: JoinAccessService = Depends(get_join_access_service),
):
    if not _JOIN_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    result = await service.issue(
        consultation_id,
        identity_user_id=auth.user.id,
        requested_capabilities=body.requested_capabilities,
        device_id=body.device.device_id if body.device else None,
        identity_session_id=auth.claims.session_id,
        now=datetime.datetime.now(datetime.UTC),
    )
    out = JoinAccessOut(
        access_grant_id=result.access_grant_id,
        join_token=result.join_token,
        expires_at=result.expires_at,
        capabilities=result.capabilities,
        waiting_room=result.waiting_room,
        configuration=JoinAccessConfigurationOut(region=result.region),
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{consultation_id}/connection-checks", summary="Run a non-clinical client connection check")
async def run_connection_check(
    consultation_id: uuid.UUID,
    body: ConnectionCheckRequest,
    auth: CurrentAuth,
    service: ConnectionCheckService = Depends(get_connection_check_service),
):
    if not _JOIN_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    result = await service.run_check(
        consultation_id,
        identity_user_id=auth.user.id,
        microphone_ok=body.microphone_ok,
        camera_ok=body.camera_ok,
        network_reachable=body.network_reachable,
    )
    return success(ConnectionCheckOut(result=result).model_dump(by_alias=True))
