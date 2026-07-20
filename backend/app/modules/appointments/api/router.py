"""Aggregates every Appointments module route file into a single router
mounted by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.appointments.api import (
    availability_exceptions_routes,
    availability_rules_routes,
    backoffice_routes,
    booking_routes,
    cancellation_routes,
    checkin_routes,
    holds_routes,
    provider_calendar_routes,
    provider_decision_routes,
    public_availability_routes,
    reschedule_routes,
    waitlist_routes,
)

appointments_router = APIRouter()

appointments_router.include_router(availability_rules_routes.router)
appointments_router.include_router(availability_exceptions_routes.router)
appointments_router.include_router(public_availability_routes.router)
appointments_router.include_router(holds_routes.router)
appointments_router.include_router(booking_routes.router)
appointments_router.include_router(provider_calendar_routes.router)
appointments_router.include_router(provider_decision_routes.router)
appointments_router.include_router(reschedule_routes.router)
appointments_router.include_router(reschedule_routes.provider_router)
appointments_router.include_router(cancellation_routes.router)
appointments_router.include_router(cancellation_routes.provider_router)
appointments_router.include_router(checkin_routes.router)
appointments_router.include_router(checkin_routes.provider_router)
appointments_router.include_router(waitlist_routes.router)
appointments_router.include_router(backoffice_routes.router)
appointments_router.include_router(backoffice_routes.provider_time_router)
