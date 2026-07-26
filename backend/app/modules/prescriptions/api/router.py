"""Top-level router aggregating every Prescriptions sub-router."""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.prescriptions.api.backoffice_routes import router as backoffice_router
from app.modules.prescriptions.api.patient_routes import router as patient_router
from app.modules.prescriptions.api.pharmacy_routes import router as pharmacy_router
from app.modules.prescriptions.api.pharmacy_routes import substitution_decision_router
from app.modules.prescriptions.api.prescriber_routes import router as prescriber_router
from app.modules.prescriptions.api.recall_routes import router as recall_router

prescriptions_router = APIRouter()
prescriptions_router.include_router(prescriber_router)
prescriptions_router.include_router(patient_router)
prescriptions_router.include_router(pharmacy_router)
prescriptions_router.include_router(substitution_decision_router)
prescriptions_router.include_router(backoffice_router)
prescriptions_router.include_router(recall_router)
