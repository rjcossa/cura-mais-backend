"""Real-time-provider webhook receiver (spec section 24). Unauthenticated
at the HTTP layer like most vendor webhooks — the real trust boundary is
the provider-specific signature check inside `WebhookService`, not an
Identity access token (a third-party vendor never has one). A caller
presenting a valid `X-Internal-Service-Token` (the same shared secret
already gating the trusted presence callbacks) bypasses the signature
check instead, mirroring this codebase's existing "simulate the
missing/external caller" precedent (Appointments' own back-office
`simulate-payment`/`simulate-consultation-event` endpoints) so tests and
back-office tooling can drive this path without computing a real HMAC.
"""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request

from app.core.config import get_settings
from app.core.envelope import success
from app.modules.consultations.api.deps import get_webhook_service
from app.modules.consultations.application.webhook_service import WebhookService

router = APIRouter(prefix="/internal/realtime/webhooks", tags=["Consultations"])


@router.post("/{provider}", summary="Receive signed provider webhooks")
async def receive_webhook(
    provider: str,
    request: Request,
    service: WebhookService = Depends(get_webhook_service),
    x_webhook_signature: Annotated[str | None, Header(alias="X-Webhook-Signature")] = None,
    x_internal_service_token: Annotated[str | None, Header(alias="X-Internal-Service-Token")] = None,
):
    settings = get_settings()
    trust_internal = bool(x_internal_service_token) and hmac.compare_digest(
        x_internal_service_token, settings.internal_service_token
    )

    body = await request.body()
    processed = await service.handle(provider, signature=x_webhook_signature, body=body, trust_internal=trust_internal)
    return success({"processed": processed})
