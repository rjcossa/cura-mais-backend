"""FastAPI application entry point for the Health Platform backend
(modular monolith — currently the Identity, Onboarding, and Providers
modules).

Run locally with:

    uvicorn app.main:app --reload

See backend/README.md for full setup instructions.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import dispose_engine, get_engine
from app.core.envelope import error_body
from app.core.exceptions import AppError, ErrorField, ValidationAppError
from app.core.logging_config import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.rate_limit import run_polling_loop as run_rate_limiter_sweep_loop
from app.modules.appointments.api.router import appointments_router
from app.modules.appointments.application.outbox_dispatcher import (
    run_polling_loop as run_appointments_outbox_loop,
)
from app.modules.appointments.application.scheduled_tasks import (
    run_polling_loop as run_appointments_scheduled_tasks,
)
from app.modules.consultations.api.router import consultations_router
from app.modules.consultations.application.outbox_dispatcher import (
    run_polling_loop as run_consultations_outbox_loop,
)
from app.modules.consultations.application.scheduled_tasks import (
    run_polling_loop as run_consultations_scheduled_tasks,
)
from app.modules.identity.api.router import identity_router
from app.modules.identity.application.outbox_dispatcher import run_polling_loop as run_identity_outbox_loop
from app.modules.nutrition.api.router import nutrition_router
from app.modules.nutrition.application.outbox_dispatcher import run_polling_loop as run_nutrition_outbox_loop
from app.modules.onboarding.api.router import onboarding_router
from app.modules.onboarding.application.outbox_dispatcher import (
    run_polling_loop as run_onboarding_outbox_loop,
)
from app.modules.onboarding.application.scheduled_tasks import (
    run_polling_loop as run_onboarding_scheduled_tasks,
)
from app.modules.orders.api.router import orders_router
from app.modules.orders.application.outbox_dispatcher import run_polling_loop as run_orders_outbox_loop
from app.modules.orders.application.scheduled_tasks import run_polling_loop as run_orders_scheduled_tasks
from app.modules.pharmacies.api.router import pharmacies_router
from app.modules.pharmacies.application.outbox_dispatcher import run_polling_loop as run_pharmacies_outbox_loop
from app.modules.prescriptions.api.router import prescriptions_router
from app.modules.prescriptions.application.outbox_dispatcher import (
    run_polling_loop as run_prescriptions_outbox_loop,
)
from app.modules.prescriptions.application.scheduled_tasks import (
    run_polling_loop as run_prescriptions_scheduled_tasks,
)
from app.modules.providers.api.router import providers_router
from app.modules.providers.application.outbox_dispatcher import run_polling_loop as run_providers_outbox_loop
from app.modules.providers.application.scheduled_tasks import (
    run_polling_loop as run_providers_scheduled_tasks,
)
from app.modules.screening.api.router import screening_router
from app.modules.screening.application.outbox_dispatcher import run_polling_loop as run_screening_outbox_loop
from app.modules.screening_definitions.api.router import screening_definitions_router
from app.modules.screening_definitions.application.outbox_dispatcher import (
    run_polling_loop as run_screening_definitions_outbox_loop,
)
from app.modules.screening_runtime.api.router import screening_runtime_router
from app.modules.screening_runtime.application.outbox_dispatcher import (
    run_polling_loop as run_screening_runtime_outbox_loop,
)
from app.modules.screening_runtime.application.scheduled_tasks import (
    run_polling_loop as run_screening_runtime_scheduled_tasks,
)
from app.modules.screening_runtime.infrastructure.sample_definitions import register_sample_definitions

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging()
    logger.info("Starting %s (environment=%s)", settings.app_name, settings.environment)

    # Fail fast rather than silently running production with the checked-in
    # dev-only crypto secrets (forgeable tokens, decryptable MFA/clinical
    # content). No-op outside production.
    settings.validate_for_production()

    # Dev/manual-testing convenience: gives the `.http` collection a real,
    # stable `versionId` to assign screenings against without a real Agent
    # 1 publish flow — see that function's docstring.
    register_sample_definitions()

    stop_event = asyncio.Event()
    background_tasks = [
        asyncio.create_task(run_rate_limiter_sweep_loop(stop_event=stop_event)),
        asyncio.create_task(run_identity_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_onboarding_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_onboarding_scheduled_tasks(stop_event=stop_event)),
        asyncio.create_task(run_providers_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_providers_scheduled_tasks(stop_event=stop_event)),
        asyncio.create_task(run_appointments_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_appointments_scheduled_tasks(stop_event=stop_event)),
        asyncio.create_task(run_screening_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_screening_runtime_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_screening_runtime_scheduled_tasks(stop_event=stop_event)),
        asyncio.create_task(run_screening_definitions_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_consultations_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_consultations_scheduled_tasks(stop_event=stop_event)),
        asyncio.create_task(run_prescriptions_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_prescriptions_scheduled_tasks(stop_event=stop_event)),
        asyncio.create_task(run_pharmacies_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_orders_outbox_loop(stop_event=stop_event)),
        asyncio.create_task(run_orders_scheduled_tasks(stop_event=stop_event)),
        asyncio.create_task(run_nutrition_outbox_loop(stop_event=stop_event)),
    ]

    yield

    stop_event.set()
    for task in background_tasks:
        task.cancel()
    for task in background_tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
    await dispose_engine()
    logger.info("Shutdown complete")


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        description=(
            "Health Platform & Digital Medicine Marketplace backend (modular monolith). "
            "**Identity**: registration, authentication, sessions, MFA, social login, and "
            "role/permission management. **Onboarding**: applicant onboarding, document "
            "review, verification checks, and maker-checker approval for doctors, "
            "nutritionists, hospitals, clinics, and pharmacies. **Providers**: professional "
            "profiles, registrations, qualifications, specialities, services, locations, "
            "institution affiliations, and publication for doctors and nutritionists. "
            "**Appointments**: provider availability, slot generation, holds, booking, "
            "payment/rescheduling/cancellation, check-in, no-shows, reminders, and waitlists. "
            "**Screening**: pre-consultation screening evaluation, clinical triage, safety "
            "flags, emergency guidance/acknowledgement, and provider review. "
            "**Screening Runtime**: assignment of published screening versions to patients, "
            "runtime questionnaire sessions, conditional visibility, answer capture, file "
            "answers, progress tracking, and immutable response submission. "
            "**Screening Definitions**: authoring, versioning, validation, maker-checker "
            "approval and publication of reusable screening questionnaire templates — "
            "sections, questions, conditional visibility rules, scoring dimensions and "
            "emergency/evaluation rules. "
            "**Consultations**: the post-booking clinical encounter — communication-session "
            "provisioning, consent, waiting room/presence, start/pause/resume/complete, "
            "secure messaging, versioned and signed clinical notes, diagnoses/observations, "
            "attachments, outcomes, prescription/referral/emergency orchestration, recording, "
            "and incidents. "
            "**Prescriptions**: prescription drafting, structural and clinical-safety "
            "validation, safety-finding acknowledgement/override, canonicalisation and "
            "signing, issuance, amendment/renewal/cancellation/expiry, patient access and "
            "pharmacy access grants, pharmacy verification/review/clarification/"
            "substitution, dispense claims, dispensation and reversal, and back-office "
            "operational controls. "
            "**Orders**: the commercial system of record for marketplace purchases — "
            "checkout session creation and submission, parent/seller order placement with "
            "real stock reservation, OTC payment to confirmation, prescription orders "
            "end-to-end (prescription attachment at checkout, pharmacist review, claiming "
            "the prescribed quantities at picking, and dispensation at collection, all "
            "against the real Prescriptions module), resolvable required actions, "
            "collection fulfilment through to completion, and cancellation with stock, "
            "prescription-claim, and refund compensation, for customers, sellers, and the "
            "back office. Scoped to single-currency, collection-only orders in this build; "
            "see the module's handoff document for what's deferred (returns/disputes, "
            "sagas, delivery). "
            "**Nutrition**: structured nutrition-care engagements between a verified "
            "nutritionist and a patient — engagement lifecycle and care-team membership, "
            "nutrition assessments and structured facts, goals, measurement recording "
            "with unit conversion, and versioned advisory-target calculations "
            "(BMI/BMR/TDEE/energy/macronutrients/hydration) with safety clamping, "
            "professional review and override, and reproduction from stored inputs, "
            "plus recipe authoring with versioning, nutrient aggregation against the "
            "Food Catalogue, allergen propagation, and back-office moderation of "
            "platform-visible recipes. "
            "See the module's handoff document for what's deferred (plan "
            "authoring/publication/assignment, meal logging, adherence, progress "
            "reviews, safety flags, referrals)."
        ),
        version="0.9.0",
        lifespan=lifespan,
        # Interactive docs and the raw schema are disabled in production.
        # FastAPI's defaults serve /docs, /redoc and /openapi.json to
        # anonymous callers, which published the complete API surface —
        # every back-office and internal endpoint, their request shapes and
        # their error codes — to anyone who asked. That is reconnaissance
        # material, not documentation, once the system holds real patients.
        # Non-production environments keep them: they are how the `.http`
        # collection and manual testing are driven.
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
        openapi_tags=[
            {"name": "Authentication", "description": "Registration, login, token refresh, logout"},
            {"name": "Verification", "description": "Email and mobile verification"},
            {"name": "Password", "description": "Password change, forgot, reset"},
            {"name": "Multi-Factor Authentication", "description": "TOTP enrolment and login challenges"},
            {"name": "Sessions", "description": "Device/session listing and revocation"},
            {"name": "Social Login", "description": "Google / Apple / Facebook sign-in"},
            {"name": "Users", "description": "Current user profile management"},
            {"name": "Back-Office Administration", "description": "Role assignment, suspension, activation"},
            {"name": "Onboarding — Applicant", "description": "Application lifecycle, sections, documents"},
            {"name": "Onboarding — Back Office", "description": "Search, assignment, risk flags, notes"},
            {"name": "Onboarding — Review", "description": "Review lifecycle and document review"},
            {
                "name": "Onboarding — Decisions",
                "description": "Verification checks, information requests, approve/reject/suspend",
            },
            {
                "name": "Providers — Self-Service",
                "description": (
                    "Profile, registrations, qualifications, specialities, languages, services, "
                    "locations, affiliations, media, publication"
                ),
            },
            {"name": "Providers — Reference Data", "description": "Reference specialities lookup"},
            {"name": "Providers — Public", "description": "Unauthenticated public provider profiles"},
            {"name": "Providers — Back Office", "description": "Search, detail, corrections, suspend/reinstate"},
            {"name": "Appointments — Provider Schedule", "description": "Availability rules and exceptions"},
            {"name": "Appointments — Public", "description": "Unauthenticated availability search"},
            {"name": "Appointments — Holds", "description": "Temporary slot reservations"},
            {"name": "Appointments — Booking", "description": "Booking, retrieval, reschedule, cancellation, check-in"},
            {
                "name": "Appointments — Provider",
                "description": "Calendar, accept/decline, cancel, check-in (provider side)",
            },
            {"name": "Appointments — Waitlist", "description": "Join/leave a provider's waitlist"},
            {
                "name": "Appointments — Back Office",
                "description": "Search, manual booking, corrections, provider time blocks",
            },
            {"name": "Screening — Results", "description": "Patient-facing screening evaluation results"},
            {
                "name": "Screening — Emergency Acknowledgement",
                "description": "Acknowledge emergency screening guidance",
            },
            {"name": "Screening — Provider Review", "description": "Provider screening review queue and decisions"},
            {
                "name": "Screening — Back Office",
                "description": "Search, retry, escalate, definition/event simulation stand-ins",
            },
            {"name": "Screening — Reference Data", "description": "Approved patient guidance message catalog"},
            {
                "name": "Screening — Internal Assignments",
                "description": "Create/cancel/replace a screening assignment (internal callers)",
            },
            {"name": "Screening — Assignments", "description": "Patient-facing assignment listing/detail"},
            {
                "name": "Screening — Sessions",
                "description": "Start/resume a screening session, runtime questionnaire, abandon",
            },
            {"name": "Screening — Answers", "description": "Save/batch-save/delete draft answers"},
            {"name": "Screening — Files", "description": "File/image answer upload requests and confirmation"},
            {"name": "Screening — Progress", "description": "Session progress and completion validation"},
            {
                "name": "Screening — Submission",
                "description": "Submit a screening session into an immutable response snapshot",
            },
            {
                "name": "Screening Definitions — Templates",
                "description": "Create, list, update metadata, deactivate screening templates",
            },
            {
                "name": "Screening Definitions — Versions",
                "description": "List, complete definition, clone, validate, submit/approve/reject/publish/retire",
            },
            {
                "name": "Screening Definitions — Sections",
                "description": "Add/update/reorder/delete sections within a draft version",
            },
            {
                "name": "Screening Definitions — Questions",
                "description": "Add/update/reorder/delete questions and options within a draft version",
            },
            {
                "name": "Screening Definitions — Visibility Rules",
                "description": "Conditional section/question visibility rules",
            },
            {"name": "Screening Definitions — Scoring", "description": "Scoring dimensions and scoring rules"},
            {
                "name": "Screening Definitions — Evaluation Rules",
                "description": "Declarative evaluation and emergency rules",
            },
            {"name": "Screening Definitions — Approval", "description": "Reviewer assignment and checklist tracking"},
            {
                "name": "Consultations",
                "description": (
                    "Retrieval, consent, participants, join access, presence, lifecycle, messaging, "
                    "notes, diagnoses, observations, attachments, outcomes, orchestration, recording"
                ),
            },
            {
                "name": "Consultations — Back Office",
                "description": "Search, operational detail, forced termination, provisioning retry, incidents",
            },
            {
                "name": "Prescriptions — Prescriber",
                "description": (
                    "Draft creation, items, validation, safety acknowledgement/override, "
                    "issue, amend/renew/cancel, lineage"
                ),
            },
            {
                "name": "Prescriptions — Patient",
                "description": "List/get, document status, pharmacy access grants, substitution decisions",
            },
            {
                "name": "Prescriptions — Pharmacy",
                "description": (
                    "Verification, review, clarification, substitution, dispense claims, dispensation, reversal"
                ),
            },
            {
                "name": "Prescriptions — Back Office",
                "description": "Search, restricted detail, dispensing block/unblock, void, integrity verification",
            },
            {
                "name": "Orders — Checkout",
                "description": (
                    "Checkout session creation, retrieval, prescription attachment, and submission (placement)"
                ),
            },
            {
                "name": "Orders — Customer",
                "description": (
                    "Current user's orders, seller-order detail, payment initiation, required actions, "
                    "prescription allocations, cancellation"
                ),
            },
            {
                "name": "Orders — Seller",
                "description": (
                    "Seller-order search/detail, prescription review (accept/reject), rejection, "
                    "collection fulfilment lifecycle, seller cancellation"
                ),
            },
            {
                "name": "Orders — Back Office",
                "description": (
                    "Order search/detail, support timeline, payment-webhook stand-in, operational cancellation"
                ),
            },
            {
                "name": "Nutrition — Engagements",
                "description": "Engagement lifecycle and care-team membership (nutritionist)",
            },
            {"name": "Nutrition — Assessments", "description": "Nutrition assessments and structured facts"},
            {"name": "Nutrition — Goals", "description": "Nutrition goal creation, update, and status changes"},
            {"name": "Nutrition — Measurements", "description": "Professional measurement recording and history"},
            {
                "name": "Nutrition — Recipes",
                "description": (
                    "Recipe authoring and versioning, ingredients with catalogue-backed nutrient "
                    "aggregation and allergen propagation, publication, and moderation submission"
                ),
            },
            {
                "name": "Nutrition — Calculations",
                "description": (
                    "Advisory BMI/BMR/TDEE/energy/macro/hydration targets, review and override, reproduction"
                ),
            },
            {"name": "Nutrition — Patient", "description": "Patient self-service reads and measurement submission"},
            {"name": "Nutrition — Back Office", "description": "Engagement search and detail"},
            {"name": "System", "description": "Health checks"},
        ],
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    app.include_router(identity_router, prefix=settings.api_v1_prefix)
    app.include_router(onboarding_router, prefix=settings.api_v1_prefix)
    app.include_router(providers_router, prefix=settings.api_v1_prefix)
    app.include_router(appointments_router, prefix=settings.api_v1_prefix)
    app.include_router(screening_router, prefix=settings.api_v1_prefix)
    app.include_router(screening_runtime_router, prefix=settings.api_v1_prefix)
    app.include_router(screening_definitions_router, prefix=settings.api_v1_prefix)
    app.include_router(consultations_router, prefix=settings.api_v1_prefix)
    app.include_router(prescriptions_router, prefix=settings.api_v1_prefix)
    app.include_router(pharmacies_router, prefix=settings.api_v1_prefix)
    app.include_router(orders_router, prefix=settings.api_v1_prefix)
    app.include_router(nutrition_router, prefix=settings.api_v1_prefix)

    @app.get("/health", tags=["System"], summary="Liveness check")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["System"], summary="Readiness check (verifies DB connectivity)")
    async def health_ready() -> dict:
        try:
            engine = get_engine()
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(status_code=503, content={"status": "unavailable", "detail": str(exc)})
        return {"status": "ready"}

    return app


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=error_body(exc))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            ErrorField(field=".".join(str(p) for p in err["loc"][1:]) or str(err["loc"][-1]), message=err["msg"])
            for err in exc.errors()
        ]
        return JSONResponse(status_code=422, content=error_body(ValidationAppError(fields)))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception while processing %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred."},
            },
        )


app = create_app()
