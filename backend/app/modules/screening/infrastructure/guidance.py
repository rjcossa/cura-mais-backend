"""Approved, non-diagnostic patient guidance message templates (spec
section 5.6 "Recommendations must use approved templates, not
unrestricted generated text") and country-configurable emergency contact
defaults (spec section 4 principle 12: "Emergency guidance must be
configurable for the operating country and service area").

Agent 3 must not generate free-form AI medical advice (spec section 4
principle 13) — every patient-facing message a recommendation/outcome
carries is looked up here by its `message_template_code`, never composed
at request time. A code with no catalog entry falls back to a generic,
still-non-diagnostic message rather than exposing the raw code or
failing the request.
"""

from __future__ import annotations

GUIDANCE_MESSAGES: dict[str, dict[str, str]] = {
    "SEEK_EMERGENCY_HELP": {
        "label": "Possible medical emergency",
        "message": (
            "Your answers may indicate an emergency. "
            "Seek immediate medical assistance or contact local emergency services."
        ),
    },
    "CONTACT_PROVIDER_URGENTLY": {
        "label": "Urgent review recommended",
        "message": "Please contact a healthcare professional urgently.",
    },
    "EXPEDITED_CONSULTATION_RECOMMENDED": {
        "label": "Priority review recommended",
        "message": "Please proceed with an expedited consultation.",
    },
    "PROCEED_TO_STANDARD_CONSULTATION": {
        "label": "Standard consultation",
        "message": "You may proceed to book a standard consultation.",
    },
    "ADDITIONAL_QUESTIONNAIRE_REQUIRED": {
        "label": "More information needed",
        "message": "Please complete an additional questionnaire before proceeding.",
    },
    "PROVIDER_REVIEW_REQUIRED_BEFORE_CONFIRMATION": {
        "label": "Clinical review required",
        "message": "A healthcare provider must review your screening result before your booking can be confirmed.",
    },
    "SCREENING_RESULT_UNAVAILABLE": {
        "label": "Result unavailable",
        "message": "Your screening result is not available yet. Please contact support for assistance.",
    },
}

_DEFAULT_GUIDANCE = {
    "label": "Screening result",
    "message": "Please refer to the guidance provided by your healthcare provider.",
}


def get_guidance_message(message_template_code: str) -> dict[str, str]:
    return GUIDANCE_MESSAGES.get(message_template_code, _DEFAULT_GUIDANCE)


# Emergency-services disclaimer required on every emergency-priority
# result (spec section 4 principle 11: "The platform must state that it
# is not an emergency service").
EMERGENCY_SERVICE_DISCLAIMER = (
    "This platform is not an emergency service and cannot dispatch emergency responders. "
    "If you believe you are experiencing a medical emergency, contact local emergency services directly."
)

# Default emergency contact reference per operating country code (spec
# principle 12). Deployment-configurable — see `Settings.screening_default_country_code`.
EMERGENCY_CONTACT_DEFAULTS: dict[str, str] = {
    "MZ": "MZ_EMERGENCY_DEFAULT",
    "ZA": "ZA_EMERGENCY_DEFAULT",
    "PT": "PT_EMERGENCY_DEFAULT",
}

_FALLBACK_EMERGENCY_CONTACT_CODE = "GENERIC_EMERGENCY_DEFAULT"


def get_default_emergency_contact_code(country_code: str) -> str:
    return EMERGENCY_CONTACT_DEFAULTS.get(country_code, _FALLBACK_EMERGENCY_CONTACT_CODE)
