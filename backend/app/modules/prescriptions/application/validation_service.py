"""Clinical and structural validation, plus safety-finding acknowledgement
and override (spec sections 8, 11.8, 11.9; iteration 2).

Prescriber-authority, patient, and encounter checks raise immediately
(they are deterministic infrastructure preconditions, matching their 403/
422 status codes in the error registry) — only medication-catalogue and
clinical-safety issues become `PrescriptionValidationFinding` rows with a
severity/disposition policy the prescriber must act on (spec 8.7). Every
call to `validate()` creates a brand-new run and brand-new findings (spec
5.4: "a point-in-time validation") rather than reusing prior finding rows,
so any earlier acknowledgement never silently carries forward onto a new
run — exactly spec 27.8's "stale acknowledgement after an item edit"
requirement.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.core.context import get_request_context
from app.modules.prescriptions.domain.enums import CONTROLLED_PRESCRIPTION_TYPES
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import (
    Prescription,
    PrescriptionSafetyAcknowledgement,
    PrescriptionValidationFinding,
    PrescriptionValidationRun,
)
from app.modules.prescriptions.domain.repositories import (
    OutboxRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
    SafetyAcknowledgementRepository,
    ValidationFindingRepository,
    ValidationRunRepository,
)
from app.modules.prescriptions.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.prescriptions.infrastructure.safety_context_adapter import MockPatientSafetyContextAdapter
from app.shared.clinical_safety.port import ClinicalSafetyPort, SafetyItemSnapshot
from app.shared.medication_catalogue.port import MedicationCataloguePort

_FINAL_RESULT_BY_MAX_SEVERITY = {
    "HARD_STOP": "FAILED",
    "OVERRIDE_REQUIRED": "PASSED_WITH_ACKNOWLEDGEMENTS",
    "REQUIRES_ACKNOWLEDGEMENT": "PASSED_WITH_ACKNOWLEDGEMENTS",
    "WARNING": "PASSED",
    "INFO": "PASSED",
}
_SEVERITY_RANK = ["INFO", "WARNING", "REQUIRES_ACKNOWLEDGEMENT", "OVERRIDE_REQUIRED", "HARD_STOP"]

_ACTION_TO_FINDING_STATUS = {
    "ACKNOWLEDGED": "ACKNOWLEDGED",
    "OVERRIDDEN": "OVERRIDDEN",
    "RESOLVED_BY_EDIT": "RESOLVED",
    "NOT_APPLICABLE": "NOT_APPLICABLE",
}


class ValidationService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        validation_run_repo: ValidationRunRepository,
        finding_repo: ValidationFindingRepository,
        ack_repo: SafetyAcknowledgementRepository,
        outbox_repo: OutboxRepository,
        providers: ProvidersAdapter,
        catalogue: MedicationCataloguePort,
        clinical_safety: ClinicalSafetyPort,
        safety_context: MockPatientSafetyContextAdapter,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._runs = validation_run_repo
        self._findings = finding_repo
        self._acks = ack_repo
        self._outbox = outbox_repo
        self._providers = providers
        self._catalogue = catalogue
        self._clinical_safety = clinical_safety
        self._safety_context = safety_context
        self._settings = settings

    async def _require_prescriber_authority(self, provider_id: uuid.UUID) -> None:
        provider = await self._providers.get_provider(provider_id)
        if provider is None:
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_NOT_FOUND")
        if provider.profile_status != "ACTIVE":
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_NOT_ACTIVE")
        if not await self._providers.can_prescribe(provider_id):
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_SCOPE_RESTRICTED")

    async def validate(
        self,
        prescription_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        validation_scope: str,
        expected_version: int,
        now: datetime.datetime,
    ) -> tuple[PrescriptionValidationRun, list[PrescriptionValidationFinding]]:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")

        await self._require_prescriber_authority(provider_id)

        items = [i for i in await self._items.list_for_prescription(prescription_id) if i.item_status == "ACTIVE"]
        if not items:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_REQUIRED")

        run = PrescriptionValidationRun(
            prescription_id=prescription_id,
            # `+ 1`: this method always touches `prescription.updated_at`
            # below (to force the `version_id_col` bump the child-row
            # finding/status-history writes wouldn't otherwise trigger — see
            # `draft_service.py`'s module docstring for the same technique),
            # so by the time this transaction commits the prescription's
            # version will already be one past what it is right now.
            # `require_issuable`'s freshness check compares against the
            # *post-commit* version, so this must anticipate that bump.
            prescription_version=prescription.version + 1,
            validation_scope=validation_scope,
            result="PENDING",
            initiated_by=actor_user_id,
            medication_catalogue_version="n/a",
            safety_rule_set_version=self._clinical_safety.get_rule_set_version(),
        )
        await self._runs.add(run)

        finding_specs: list[dict] = []

        if prescription.prescription_type in CONTROLLED_PRESCRIPTION_TYPES:
            finding_specs.append(
                {
                    "category": "CONTROLLED_DRUG_RESTRICTION",
                    "finding_code": "CONTROLLED_MEDICATION_NOT_SUPPORTED",
                    "severity": "HARD_STOP",
                    "message": "Controlled medicines are not supported in this jurisdiction yet.",
                    "item_ids": [],
                    "acknowledgement_allowed": False,
                    "override_allowed": False,
                }
            )

        for item in items:
            catalogue_item = await self._catalogue.get_medication(item.medication_catalogue_item_id)
            if catalogue_item is None:
                finding_specs.append(
                    {
                        "category": "MEDICATION_UNAVAILABLE",
                        "finding_code": "MEDICATION_NOT_FOUND",
                        "severity": "HARD_STOP",
                        "message": "The medication could not be found in the catalogue.",
                        "item_ids": [item.id],
                        "acknowledgement_allowed": False,
                        "override_allowed": False,
                    }
                )
                continue
            if catalogue_item.recalled:
                finding_specs.append(
                    {
                        "category": "MEDICATION_RECALL",
                        "finding_code": "MEDICATION_RECALLED",
                        "severity": "HARD_STOP",
                        "message": f"{catalogue_item.generic_name} has been recalled.",
                        "item_ids": [item.id],
                        "acknowledgement_allowed": False,
                        "override_allowed": False,
                    }
                )
            elif not catalogue_item.active:
                finding_specs.append(
                    {
                        "category": "MEDICATION_UNAVAILABLE",
                        "finding_code": "MEDICATION_INACTIVE",
                        "severity": "HARD_STOP",
                        "message": f"{catalogue_item.generic_name} is not active in the catalogue.",
                        "item_ids": [item.id],
                        "acknowledgement_allowed": False,
                        "override_allowed": False,
                    }
                )

        safety_context = await self._safety_context.get_safety_context(prescription.patient_id)
        safety_snapshots = [
            SafetyItemSnapshot(
                item_id=item.id,
                ingredient_codes=[ing["ingredientCode"] for ing in item.active_ingredients_snapshot],
                route_code=item.route_code,
                dose_value=float(item.dose_value) if item.dose_value is not None else None,
                duration_days=item.duration_days,
                as_needed=item.as_needed,
            )
            for item in items
        ]
        safety_findings = await self._clinical_safety.evaluate_prescription(
            items=safety_snapshots,
            allergy_ingredient_codes=safety_context.allergy_ingredient_codes,
            clinical_context_available=safety_context.available,
        )
        for sf in safety_findings:
            finding_specs.append(
                {
                    "category": sf.category,
                    "finding_code": sf.finding_code,
                    "severity": sf.severity,
                    "message": sf.message,
                    "item_ids": sf.item_ids,
                    "acknowledgement_allowed": sf.acknowledgement_allowed,
                    "override_allowed": sf.override_allowed,
                    "clinical_detail": sf.clinical_detail,
                }
            )

        findings: list[PrescriptionValidationFinding] = []
        for spec in finding_specs:
            finding = PrescriptionValidationFinding(
                validation_run_id=run.id,
                prescription_id=prescription_id,
                prescription_item_id=spec["item_ids"][0] if spec["item_ids"] else None,
                category=spec["category"],
                finding_code=spec["finding_code"],
                severity=spec["severity"],
                status="OPEN",
                message=spec["message"],
                clinical_detail=spec.get("clinical_detail"),
                acknowledgement_allowed=spec["acknowledgement_allowed"],
                override_allowed=spec["override_allowed"],
            )
            await self._findings.add(finding)
            findings.append(finding)

        max_severity = "INFO"
        for spec in finding_specs:
            if _SEVERITY_RANK.index(spec["severity"]) > _SEVERITY_RANK.index(max_severity):
                max_severity = spec["severity"]
        run.result = _FINAL_RESULT_BY_MAX_SEVERITY[max_severity]
        run.completed_at = now
        run.valid_until = now + datetime.timedelta(minutes=self._settings.prescription_validation_freshness_minutes)

        prescription.last_validation_run_id = run.id
        prescription.updated_at = now
        prescription.updated_by = actor_user_id

        await self._outbox.enqueue(
            PrescriptionEvent.VALIDATION_COMPLETED,
            {"prescriptionId": str(prescription_id), "validationRunId": str(run.id), "result": run.result},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return run, findings

    async def acknowledge_finding(
        self,
        prescription_id: uuid.UUID,
        finding_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        action: str,
        reason_code: str,
        clinical_rationale: str,
        expected_prescription_version: int,
        mfa_verified: bool,
        now: datetime.datetime,
    ) -> PrescriptionSafetyAcknowledgement:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.version != expected_prescription_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")

        finding = await self._findings.get_by_id_for_update(finding_id)
        if finding is None or finding.prescription_id != prescription_id:
            raise PrescriptionError.for_code("PRESCRIPTION_SAFETY_FINDING_NOT_FOUND")
        if finding.validation_run_id != prescription.last_validation_run_id:
            raise PrescriptionError.for_code("PRESCRIPTION_VALIDATION_STALE")

        if not reason_code or not clinical_rationale:
            raise PrescriptionError.for_code(
                "PRESCRIPTION_ITEM_INVALID", "A reason code and clinical rationale are required."
            )

        if action == "OVERRIDDEN":
            if not finding.override_allowed:
                raise PrescriptionError.for_code("PRESCRIPTION_SAFETY_OVERRIDE_NOT_ALLOWED")
            if not mfa_verified:
                raise PrescriptionError.for_code("PRESCRIPTION_MFA_REQUIRED")
        elif action == "ACKNOWLEDGED":
            if not finding.acknowledgement_allowed:
                raise PrescriptionError.for_code("PRESCRIPTION_SAFETY_OVERRIDE_NOT_ALLOWED")
        elif action not in _ACTION_TO_FINDING_STATUS:
            raise PrescriptionError.for_code("VALIDATION_ERROR", f"Unsupported acknowledgement action '{action}'.")

        ctx = get_request_context()
        ack = PrescriptionSafetyAcknowledgement(
            prescription_id=prescription_id,
            validation_run_id=finding.validation_run_id,
            finding_id=finding.id,
            action=action,
            reason_code=reason_code,
            clinical_rationale=clinical_rationale,
            acknowledged_by_user_id=actor_user_id,
            acknowledged_by_provider_id=provider_id,
            authentication_assurance="AAL2" if mfa_verified else "AAL1",
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        await self._acks.add(ack)

        finding.status = _ACTION_TO_FINDING_STATUS[action]
        finding.resolved_at = now

        # Deliberately does NOT touch `prescription.updated_at`/`updated_by`
        # — acknowledging a finding doesn't change the draft's clinical
        # content, so it must not bump `prescription.version` (a bump here
        # would desynchronise it from the `run.prescription_version` the
        # current validation run already committed to in `validate()`,
        # making every subsequent `require_issuable` freshness check see a
        # false staleness).

        event = (
            PrescriptionEvent.SAFETY_FINDING_OVERRIDDEN
            if action == "OVERRIDDEN"
            else PrescriptionEvent.SAFETY_FINDING_ACKNOWLEDGED
        )
        await self._outbox.enqueue(
            event,
            {"prescriptionId": str(prescription_id), "findingId": str(finding_id), "action": action},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return ack

    async def require_issuable(self, prescription: Prescription) -> list[PrescriptionValidationFinding]:
        """Re-used at final issue (spec 17.4's "confirm FINAL_ISSUE validation
        matches the exact version"): the current validation run must exist,
        be fresh, and have no unresolved HARD_STOP or unresolved actionable
        finding. Returns the current findings for the caller to embed in an
        error response if issue is blocked.
        """
        if prescription.last_validation_run_id is None:
            raise PrescriptionError.for_code(
                "PRESCRIPTION_VALIDATION_FAILED", "No validation has been run for this draft."
            )
        run = await self._runs.get_by_id(prescription.last_validation_run_id)
        if run is None or run.prescription_version != prescription.version:
            raise PrescriptionError.for_code("PRESCRIPTION_VALIDATION_STALE")
        if run.valid_until is not None and run.valid_until < datetime.datetime.now(datetime.UTC):
            raise PrescriptionError.for_code("PRESCRIPTION_VALIDATION_STALE")

        findings = await self._findings.list_for_run(run.id)
        # Hard-stop findings get the more specific error code even though
        # `run.result` is also "FAILED" for them — checked before the
        # generic result check so PRESCRIPTION_HARD_STOP_FINDING isn't
        # shadowed by PRESCRIPTION_VALIDATION_FAILED (a hard stop is the
        # only way `validate()` ever produces a FAILED result today).
        blocking = [f for f in findings if f.severity == "HARD_STOP" and f.status == "OPEN"]
        if blocking:
            raise PrescriptionError.for_code(
                "PRESCRIPTION_HARD_STOP_FINDING", details={"blockingFindingIds": [str(f.id) for f in blocking]}
            )
        if run.result not in {"PASSED", "PASSED_WITH_ACKNOWLEDGEMENTS"}:
            raise PrescriptionError.for_code("PRESCRIPTION_VALIDATION_FAILED", details={"validationRunId": str(run.id)})

        unresolved = [
            f
            for f in findings
            if f.status == "OPEN" and f.severity in {"REQUIRES_ACKNOWLEDGEMENT", "OVERRIDE_REQUIRED"}
        ]
        if unresolved:
            raise PrescriptionError.for_code(
                "PRESCRIPTION_SAFETY_ACKNOWLEDGEMENT_REQUIRED",
                details={"unresolvedFindingIds": [str(f.id) for f in unresolved]},
            )
        return findings
