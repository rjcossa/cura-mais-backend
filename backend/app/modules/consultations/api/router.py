"""Aggregates every Consultation module route file into a single router
mounted by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.consultations.api import (
    attachment_routes,
    backoffice_routes,
    consent_routes,
    consultation_routes,
    diagnosis_routes,
    join_access_routes,
    lifecycle_routes,
    message_routes,
    note_routes,
    observation_routes,
    orchestration_routes,
    participant_routes,
    presence_routes,
    recording_routes,
    summary_routes,
    webhook_routes,
)

consultations_router = APIRouter()

consultations_router.include_router(consultation_routes.router)
consultations_router.include_router(consultation_routes.appointment_router)
consultations_router.include_router(join_access_routes.router)
consultations_router.include_router(presence_routes.router)
consultations_router.include_router(consent_routes.router)
consultations_router.include_router(participant_routes.router)
consultations_router.include_router(participant_routes.provider_router)
consultations_router.include_router(lifecycle_routes.router)
consultations_router.include_router(backoffice_routes.router)
consultations_router.include_router(message_routes.router)
consultations_router.include_router(note_routes.router)
consultations_router.include_router(summary_routes.router)
consultations_router.include_router(diagnosis_routes.router)
consultations_router.include_router(observation_routes.router)
consultations_router.include_router(attachment_routes.router)
consultations_router.include_router(orchestration_routes.router)
consultations_router.include_router(recording_routes.router)
consultations_router.include_router(webhook_routes.router)
