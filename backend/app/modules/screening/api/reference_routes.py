"""Read-only screening reference data (spec section 2 —
`ScreeningEvaluationReferenceController`): the approved patient guidance
message catalog (spec section 5.6 — "Recommendations must use approved
templates, not unrestricted generated text") and the emergency-services
disclaimer every emergency result must carry (spec section 4 principle
11). No authentication required — this is static, non-personal reference
data, the same visibility level Providers' own reference-speciality
lookup uses.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.envelope import success
from app.modules.screening.infrastructure.guidance import EMERGENCY_SERVICE_DISCLAIMER, GUIDANCE_MESSAGES

router = APIRouter(prefix="/screenings/reference", tags=["Screening — Reference Data"])


@router.get("/guidance-messages", summary="List approved patient guidance message templates")
async def list_guidance_messages():
    return success(
        {
            "messages": [
                {"code": code, "label": entry["label"], "message": entry["message"]}
                for code, entry in GUIDANCE_MESSAGES.items()
            ],
            "emergencyServiceDisclaimer": EMERGENCY_SERVICE_DISCLAIMER,
        }
    )
