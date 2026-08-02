#!/usr/bin/env python
"""Idempotently seeds the initial roles and permissions (spec sections
4.3, 4.4) and a sensible default role -> permission mapping. Safe to
re-run — existing rows are left alone, only missing ones are inserted.

Usage:
    python -m scripts.seed_roles_permissions
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.modules.identity.domain.enums import PermissionCode, RoleCode  # noqa: E402
from app.modules.identity.domain.models import Permission, Role, RolePermission  # noqa: E402

ROLE_DEFINITIONS: dict[RoleCode, str] = {
    RoleCode.PATIENT: "Patient",
    RoleCode.DOCTOR_APPLICANT: "Doctor (pending approval)",
    RoleCode.DOCTOR: "Doctor",
    RoleCode.NUTRITIONIST_APPLICANT: "Nutritionist (pending approval)",
    RoleCode.NUTRITIONIST: "Nutritionist",
    RoleCode.HOSPITAL_ADMIN: "Hospital / clinic administrator",
    RoleCode.PHARMACY_ADMIN: "Pharmacy administrator",
    RoleCode.BACK_OFFICE_REVIEWER: "Back-office reviewer",
    RoleCode.BACK_OFFICE_APPROVER: "Back-office approver",
    RoleCode.SUPPORT_AGENT: "Support agent",
    RoleCode.PLATFORM_ADMIN: "Platform administrator",
}

PERMISSION_DESCRIPTIONS: dict[PermissionCode, str] = {
    PermissionCode.USER_SELF_READ: "Read own user record",
    PermissionCode.USER_SELF_UPDATE: "Update own user record",
    PermissionCode.SESSION_SELF_REVOKE: "Revoke own sessions",
    PermissionCode.ROLE_ASSIGN: "Assign a role to a user",
    PermissionCode.ROLE_REVOKE: "Revoke a role from a user",
    PermissionCode.USER_ADMIN_READ: "Read any user's account (admin)",
    PermissionCode.USER_ADMIN_SUSPEND: "Suspend a user account",
    PermissionCode.USER_ADMIN_ACTIVATE: "Reactivate a user account",
    PermissionCode.SESSION_ADMIN_REVOKE: "Revoke any user's sessions (admin)",
    # Onboarding: applicant self-service
    PermissionCode.ONBOARDING_APPLICATION_READ_SELF: "Read own onboarding application",
    PermissionCode.ONBOARDING_APPLICATION_UPDATE_SELF: "Update own onboarding application",
    PermissionCode.ONBOARDING_APPLICATION_SUBMIT_SELF: "Submit own onboarding application",
    PermissionCode.ONBOARDING_DOCUMENT_MANAGE_SELF: "Upload/replace/delete own onboarding documents",
    PermissionCode.ONBOARDING_INFORMATION_REQUEST_READ_SELF: "Read information requests on own application",
    PermissionCode.ONBOARDING_INFORMATION_REQUEST_RESPOND_SELF: "Respond to information requests on own application",
    PermissionCode.ONBOARDING_APPLICATION_WITHDRAW_SELF: "Withdraw own onboarding application",
    # Onboarding: reviewer
    PermissionCode.ONBOARDING_APPLICATION_SEARCH: "Search onboarding applications",
    PermissionCode.ONBOARDING_APPLICATION_READ: "Read any onboarding application",
    PermissionCode.ONBOARDING_APPLICATION_ASSIGN: "Assign an onboarding application to a reviewer",
    PermissionCode.ONBOARDING_APPLICATION_CLAIM: "Claim an unassigned onboarding application",
    PermissionCode.ONBOARDING_REVIEW_START: "Start a review on an onboarding application",
    PermissionCode.ONBOARDING_CHECKLIST_UPDATE: "Update review checklist items",
    PermissionCode.ONBOARDING_DOCUMENT_REVIEW: "Accept/reject an onboarding application document",
    PermissionCode.ONBOARDING_VERIFICATION_EXECUTE: "Create/complete verification checks",
    PermissionCode.ONBOARDING_INFORMATION_REQUEST: "Create information requests on an application",
    PermissionCode.ONBOARDING_REVIEW_COMPLETE: "Complete a review with a recommendation",
    PermissionCode.ONBOARDING_RISK_FLAG_MANAGE: "Raise/resolve onboarding risk flags",
    # Onboarding: approver (deliberately NOT granted to BACK_OFFICE_REVIEWER — maker-checker)
    PermissionCode.ONBOARDING_APPLICATION_APPROVE: "Approve an onboarding application",
    PermissionCode.ONBOARDING_APPLICATION_CONDITIONALLY_APPROVE: "Conditionally approve an onboarding application",
    PermissionCode.ONBOARDING_APPLICATION_REJECT: "Reject an onboarding application",
    PermissionCode.ONBOARDING_APPLICANT_SUSPEND: "Suspend an approved applicant/provider",
    PermissionCode.ONBOARDING_APPLICANT_REINSTATE: "Reinstate a suspended applicant/provider",
    # Onboarding: administrative
    PermissionCode.ONBOARDING_RULE_MANAGE: "Manage onboarding document requirement rules",
    PermissionCode.ONBOARDING_CHECKLIST_MANAGE: "Manage onboarding review checklist templates",
    PermissionCode.ONBOARDING_APPLICATION_REASSIGN: "Reassign an onboarding application between reviewers",
    PermissionCode.ONBOARDING_DECISION_CORRECT: "Issue an administrative correction to a final decision",
    PermissionCode.ONBOARDING_AUDIT_READ: "Read onboarding audit/history records",
    # Providers: self-service
    PermissionCode.PROVIDER_PROFILE_READ_SELF: "Read own provider profile",
    PermissionCode.PROVIDER_PROFILE_UPDATE_SELF: "Update own provider profile",
    PermissionCode.PROVIDER_REGISTRATION_MANAGE_SELF: "Manage own professional registrations",
    PermissionCode.PROVIDER_QUALIFICATION_MANAGE_SELF: "Manage own qualifications",
    PermissionCode.PROVIDER_SPECIALITY_MANAGE_SELF: "Manage own specialities",
    PermissionCode.PROVIDER_LANGUAGE_MANAGE_SELF: "Manage own consultation languages",
    PermissionCode.PROVIDER_SERVICE_MANAGE_SELF: "Manage own services",
    PermissionCode.PROVIDER_LOCATION_MANAGE_SELF: "Manage own practice locations",
    PermissionCode.PROVIDER_AFFILIATION_MANAGE_SELF: "Manage own institution affiliations",
    PermissionCode.PROVIDER_PUBLICATION_MANAGE_SELF: "Publish/unpublish own provider profile",
    # Providers: back office
    PermissionCode.PROVIDER_SEARCH: "Search provider profiles",
    PermissionCode.PROVIDER_READ: "Read any provider profile",
    PermissionCode.PROVIDER_CORRECT: "Administratively correct provider data",
    PermissionCode.PROVIDER_HIDE: "Administratively hide a provider profile",
    PermissionCode.PROVIDER_SUSPEND: "Suspend a provider profile",
    PermissionCode.PROVIDER_REINSTATE: "Reinstate a provider",
    PermissionCode.PROVIDER_STATUS_HISTORY_READ: "Read provider status history",
    PermissionCode.PROVIDER_PUBLICATION_HISTORY_READ: "Read provider publication history",
    PermissionCode.PROVIDER_AFFILIATION_CONFIRM: "Confirm a provider's institution affiliation",
    PermissionCode.PROVIDER_AFFILIATION_REJECT: "Reject a provider's institution affiliation",
    # Appointments: patient self-service
    PermissionCode.APPOINTMENT_AVAILABILITY_SEARCH: "Search public provider availability",
    PermissionCode.APPOINTMENT_HOLD_CREATE: "Create a temporary appointment-slot hold",
    PermissionCode.APPOINTMENT_HOLD_RELEASE_SELF: "Release own appointment-slot hold",
    PermissionCode.APPOINTMENT_BOOK_SELF: "Book an appointment",
    PermissionCode.APPOINTMENT_READ_SELF: "Read own appointments",
    PermissionCode.APPOINTMENT_RESCHEDULE_SELF: "Reschedule own appointment",
    PermissionCode.APPOINTMENT_CANCEL_SELF: "Cancel own appointment",
    PermissionCode.APPOINTMENT_CHECK_IN_SELF: "Check in to own appointment",
    PermissionCode.APPOINTMENT_WAITLIST_MANAGE_SELF: "Join/leave an appointment waitlist",
    # Appointments: provider self-service
    PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF: "Manage own availability rules and exceptions",
    PermissionCode.PROVIDER_APPOINTMENT_READ_SELF: "Read own appointments (provider calendar)",
    PermissionCode.PROVIDER_APPOINTMENT_ACCEPT_SELF: "Accept a pending-confirmation appointment",
    PermissionCode.PROVIDER_APPOINTMENT_DECLINE_SELF: "Decline a pending-confirmation appointment",
    PermissionCode.PROVIDER_APPOINTMENT_RESCHEDULE_SELF: "Propose rescheduling an own appointment",
    PermissionCode.PROVIDER_APPOINTMENT_CANCEL_SELF: "Cancel an own appointment",
    PermissionCode.PROVIDER_APPOINTMENT_CHECK_IN_SELF: "Check in to an own appointment",
    PermissionCode.PROVIDER_APPOINTMENT_ATTENDANCE_UPDATE_SELF: "Update attendance on an own appointment",
    # Appointments: back office
    PermissionCode.APPOINTMENT_SEARCH: "Search appointments",
    PermissionCode.APPOINTMENT_READ: "Read any appointment",
    PermissionCode.APPOINTMENT_CREATE_MANUAL: "Create a manual appointment booking",
    PermissionCode.APPOINTMENT_CONFIRM_OVERRIDE: "Manually confirm an appointment / simulate a payment or consultation "
    "event",
    PermissionCode.APPOINTMENT_CANCEL_OVERRIDE: "Cancel an appointment as the platform",
    PermissionCode.APPOINTMENT_STATUS_CORRECT: "Administratively correct an appointment's status / mark a no-show",
    PermissionCode.PROVIDER_TIME_BLOCK: "Block provider time administratively",
    PermissionCode.APPOINTMENT_AUDIT_READ: "Read appointment audit/history records",
    # Screening evaluation: patient self-service
    PermissionCode.SCREENING_RESULT_READ_SELF: "Read own screening result",
    PermissionCode.SCREENING_EMERGENCY_ACKNOWLEDGE_SELF: "Acknowledge own emergency screening guidance",
    # Screening evaluation: provider
    PermissionCode.SCREENING_REVIEW_QUEUE_READ_SELF: "Read own screening review queue",
    PermissionCode.SCREENING_REVIEW_READ_SELF: "Read a screening review assigned to own provider",
    PermissionCode.SCREENING_REVIEW_START_SELF: "Start a screening review",
    PermissionCode.SCREENING_REVIEW_COMPLETE_SELF: "Complete a screening review with a decision",
    PermissionCode.SCREENING_PRIORITY_OVERRIDE: "Downgrade an emergency screening priority / make a clinical "
    "back-office escalation decision",
    # Screening evaluation: back office
    PermissionCode.SCREENING_EVALUATION_SEARCH: "Search screening evaluations",
    PermissionCode.SCREENING_EVALUATION_RETRY: "Retry a failed screening evaluation / simulate inbound events",
    PermissionCode.SCREENING_EVALUATION_AUDIT_READ: "Read screening evaluation audit/history records",
    PermissionCode.SCREENING_REVIEW_REASSIGN: "Reassign a screening review between reviewers",
    # Screening definitions (agent-1) — added here only to unblock this
    # shared seed script's `set(PermissionCode)` PLATFORM_ADMIN catch-all
    # (every `PermissionCode` member needs a description before it can be
    # seeded); Agent 1's own build owns refining these and adding its own
    # ROLE_PERMISSIONS grants.
    PermissionCode.SCREENING_TEMPLATE_CREATE_SELF: "Create an own (provider-owned) screening template",
    PermissionCode.SCREENING_TEMPLATE_READ_SELF: "Read an own screening template",
    PermissionCode.SCREENING_TEMPLATE_UPDATE_SELF: "Update an own screening template",
    PermissionCode.SCREENING_TEMPLATE_SUBMIT_SELF: "Submit an own screening template for review",
    PermissionCode.SCREENING_TEMPLATE_CREATE_PLATFORM: "Create a platform-owned screening template",
    PermissionCode.SCREENING_TEMPLATE_UPDATE_PLATFORM: "Update a platform-owned screening template",
    PermissionCode.SCREENING_TEMPLATE_REVIEW: "Review a screening template submitted for approval",
    PermissionCode.SCREENING_TEMPLATE_APPROVE: "Approve a screening template version",
    PermissionCode.SCREENING_TEMPLATE_PUBLISH: "Publish a screening template version",
    PermissionCode.SCREENING_TEMPLATE_RETIRE: "Retire a published screening template version",
    # Screening runtime: patient self-service
    PermissionCode.SCREENING_ASSIGNMENT_READ_SELF: "Read own screening assignments",
    PermissionCode.SCREENING_SESSION_START_SELF: "Start/resume/abandon own screening session",
    PermissionCode.SCREENING_SESSION_READ_SELF: "Read own screening session/progress/runtime form",
    PermissionCode.SCREENING_ANSWER_WRITE_SELF: "Save/delete own draft screening answers",
    PermissionCode.SCREENING_FILE_UPLOAD_SELF: "Upload a file/image answer for own screening session",
    PermissionCode.SCREENING_SESSION_SUBMIT_SELF: "Submit own screening session",
    # Screening runtime: provider/internal
    PermissionCode.SCREENING_ASSIGNMENT_CREATE: "Create a screening assignment",
    PermissionCode.SCREENING_ASSIGNMENT_CANCEL: "Cancel a screening assignment",
    PermissionCode.SCREENING_RESPONSE_SNAPSHOT_READ_CLINICAL: "Read a submitted screening response snapshot for "
    "clinical purposes",
    # Consultations: patient/guardian self-service
    PermissionCode.CONSULTATION_READ_SELF: "Read own consultations",
    PermissionCode.CONSULTATION_CONSENT_MANAGE_SELF: "Grant/decline/withdraw own consultation consent",
    PermissionCode.CONSULTATION_JOIN_SELF: "Obtain join access to own consultation",
    PermissionCode.CONSULTATION_MESSAGE_SELF: "Send/read secure messages in own consultation",
    PermissionCode.CONSULTATION_ATTACHMENT_MANAGE_SELF: "Upload/list/remove own consultation attachments",
    PermissionCode.CONSULTATION_SUMMARY_READ_SELF: "Read own consultation's patient-visible summary",
    PermissionCode.CONSULTATION_PARTICIPANT_ACCEPT_SELF: "Accept an own consultation participant invitation",
    # Consultations: assigned provider
    PermissionCode.CONSULTATION_READ_ASSIGNED: "Read an assigned consultation",
    PermissionCode.CONSULTATION_JOIN_ASSIGNED: "Obtain join access to an assigned consultation",
    PermissionCode.CONSULTATION_START_ASSIGNED: "Start an assigned consultation encounter",
    PermissionCode.CONSULTATION_COMPLETE_ASSIGNED: "Pause/resume/complete an assigned consultation encounter",
    PermissionCode.CONSULTATION_MESSAGE_ASSIGNED: "Send/read secure messages in an assigned consultation",
    PermissionCode.CONSULTATION_NOTE_READ_ASSIGNED: "Read the clinical note for an assigned consultation",
    PermissionCode.CONSULTATION_NOTE_WRITE_ASSIGNED: "Save a clinical note draft for an assigned consultation",
    PermissionCode.CONSULTATION_NOTE_SIGN_ASSIGNED: "Sign/amend the clinical note for an assigned consultation",
    PermissionCode.CONSULTATION_DIAGNOSIS_MANAGE_ASSIGNED: (
        "Add/update/retract a diagnosis for an assigned consultation"
    ),
    PermissionCode.CONSULTATION_OBSERVATION_MANAGE_ASSIGNED: "Add an observation for an assigned consultation",
    PermissionCode.CONSULTATION_ATTACHMENT_MANAGE_ASSIGNED: "Manage attachments for an assigned consultation",
    PermissionCode.CONSULTATION_PARTICIPANT_INVITE_ASSIGNED: (
        "Invite/revoke an interpreter or additional provider on an assigned consultation"
    ),
    PermissionCode.CONSULTATION_RECORDING_MANAGE_ASSIGNED: "Start/stop recording for an assigned consultation",
    PermissionCode.CONSULTATION_PRESCRIPTION_REQUEST: "Request a prescription from an assigned consultation",
    PermissionCode.CONSULTATION_REFERRAL_REQUEST: "Request a referral from an assigned consultation",
    PermissionCode.CONSULTATION_EMERGENCY_ESCALATE: "Declare an emergency escalation on an assigned consultation",
    # Consultations: back office
    PermissionCode.CONSULTATION_SEARCH: "Search consultation operational metadata",
    PermissionCode.CONSULTATION_OPERATIONAL_READ: "Read consultation operational detail",
    PermissionCode.CONSULTATION_PROVISIONING_RETRY: "Manually retry communication-session provisioning",
    PermissionCode.CONSULTATION_FORCE_TERMINATE: "Forcibly terminate a live consultation encounter",
    PermissionCode.CONSULTATION_INCIDENT_MANAGE: "Manage consultation incidents",
    # Consultations: clinical governance — deliberately not granted to any
    # role below except PLATFORM_ADMIN (via its `set(PermissionCode)`
    # catch-all) until a real break-glass reviewer-group policy exists
    # (spec section 41 lists this as an open launch decision).
    PermissionCode.CONSULTATION_CLINICAL_READ_ELEVATED: "Read clinical content outside ordinary participant/assignment "
    "rules",
    PermissionCode.CONSULTATION_NOTE_VOID: "Void a signed clinical note through clinical governance",
    PermissionCode.CONSULTATION_RECORDING_ACCESS: "Access a consultation recording artifact",
    PermissionCode.CONSULTATION_BREAK_GLASS: "Invoke break-glass emergency clinical access",
    # Prescriptions: prescriber self-service
    PermissionCode.PRESCRIPTION_CREATE_SELF: "Create a prescription draft",
    PermissionCode.PRESCRIPTION_READ_SELF: "Read an own prescription (prescriber or patient)",
    PermissionCode.PRESCRIPTION_UPDATE_DRAFT_SELF: "Update an own prescription draft or its items",
    PermissionCode.PRESCRIPTION_VALIDATE_SELF: "Run validation on an own prescription draft",
    PermissionCode.PRESCRIPTION_SAFETY_ACKNOWLEDGE_SELF: "Acknowledge a safety finding on an own prescription draft",
    PermissionCode.PRESCRIPTION_SAFETY_OVERRIDE_SELF: "Override a safety finding on an own prescription draft",
    PermissionCode.PRESCRIPTION_ISSUE_SELF: "Issue an own prescription draft",
    PermissionCode.PRESCRIPTION_AMEND_SELF: "Amend an own issued prescription",
    PermissionCode.PRESCRIPTION_RENEW_SELF: "Renew an own issued prescription",
    PermissionCode.PRESCRIPTION_CANCEL_SELF: "Cancel an own issued prescription",
    PermissionCode.PRESCRIPTION_CLARIFICATION_RESPOND_SELF: "Resolve a pharmacy clarification on an own prescription",
    PermissionCode.PRESCRIPTION_SUBSTITUTION_DECIDE_SELF: "Decide a proposed substitution (prescriber or patient)",
    PermissionCode.PRESCRIPTION_FULFILMENT_READ_SELF: "Read fulfilment history for an own prescription",
    # Prescriptions: patient self-service
    PermissionCode.PRESCRIPTION_DOCUMENT_READ_SELF: "Read the document status of an own prescription",
    PermissionCode.PRESCRIPTION_ACCESS_GRANT_SELF: "Grant a pharmacy access to an own prescription",
    PermissionCode.PRESCRIPTION_ACCESS_REVOKE_SELF: "Revoke a pharmacy access grant on an own prescription",
    # Prescriptions: pharmacy
    PermissionCode.PRESCRIPTION_VERIFY: "Verify a prescription's authenticity and current status",
    PermissionCode.PRESCRIPTION_PHARMACY_REVIEW: "Create, approve, or reject a pharmacy review",
    PermissionCode.PRESCRIPTION_CLARIFICATION_REQUEST: "Request a clarification from the prescriber or patient",
    PermissionCode.PRESCRIPTION_SUBSTITUTION_PROPOSE: "Propose a generic substitution",
    PermissionCode.PRESCRIPTION_DISPENSE_CLAIM_CREATE: "Reserve prescription quantity via a dispense claim",
    PermissionCode.PRESCRIPTION_DISPENSE_CLAIM_RELEASE: "Release an unconsumed dispense claim",
    PermissionCode.PRESCRIPTION_DISPENSATION_RECORD: "Record a dispensation against a prescription",
    PermissionCode.PRESCRIPTION_DISPENSATION_REVERSE: "Reverse a previously recorded dispensation",
    PermissionCode.PRESCRIPTION_FULFILMENT_READ: "Read fulfilment activity within lawful pharmacy scope",
    # Prescriptions: back office
    PermissionCode.PRESCRIPTION_SEARCH: "Search prescription operational metadata",
    PermissionCode.PRESCRIPTION_READ_RESTRICTED: "Read masked back-office prescription detail",
    PermissionCode.PRESCRIPTION_VOID: "Administratively void a prescription",
    PermissionCode.PRESCRIPTION_DISPENSING_BLOCK: "Administratively block dispensing on a prescription",
    PermissionCode.PRESCRIPTION_DISPENSING_UNBLOCK: "Administratively unblock dispensing on a prescription",
    PermissionCode.PRESCRIPTION_DISPENSATION_REVERSAL_APPROVE: "Approve a dispensation reversal requiring elevated "
    "authority",
    PermissionCode.PRESCRIPTION_AUDIT_READ: "Read prescription audit and integrity-verification data",
    PermissionCode.PRESCRIPTION_SECURITY_INVESTIGATE: "Investigate suspected prescription fraud or misuse",
    PermissionCode.PRESCRIPTION_PHARMACY_DIRECTORY_MANAGE: "Register pharmacies, branches, and pharmacists into the "
    "pharmacy directory",
    PermissionCode.PRESCRIPTION_MEDICATION_RECALL_MANAGE: "Apply or lift a medication recall across affected "
    "prescriptions",
    # Pharmacies: self-service
    PermissionCode.PHARMACY_PROFILE_READ_SELF: "Read own pharmacy operational profile",
    PermissionCode.PHARMACY_PROFILE_UPDATE_SELF: "Update own pharmacy operational profile",
    PermissionCode.PHARMACY_BRANCH_READ_SELF: "Read own pharmacy's branches",
    PermissionCode.PHARMACY_BRANCH_MANAGE_SELF: "Create, update, and activate own pharmacy's branches",
    PermissionCode.PHARMACY_STAFF_READ_SELF: "Read own pharmacy's staff assignments",
    PermissionCode.PHARMACY_STAFF_MANAGE_SELF: "Assign and revoke own pharmacy's staff",
    PermissionCode.PHARMACY_LISTING_READ_SELF: "Read own pharmacy's medicine listings",
    PermissionCode.PHARMACY_LISTING_CREATE_SELF: "Create a medicine listing at own pharmacy's branch",
    PermissionCode.PHARMACY_LISTING_UPDATE_SELF: "Update own pharmacy's medicine listing",
    PermissionCode.PHARMACY_LISTING_ACTIVATE_SELF: "Activate or deactivate own pharmacy's medicine listing",
    PermissionCode.PHARMACY_LISTING_ARCHIVE_SELF: "Archive own pharmacy's medicine listing",
    PermissionCode.PHARMACY_PRICE_MANAGE_SELF: "Set own pharmacy's listing prices",
    PermissionCode.PHARMACY_IMPORT_MANAGE_SELF: "Submit and commit bulk catalogue imports",
    PermissionCode.PHARMACY_INVENTORY_READ_SELF: "Read own pharmacy's inventory",
    PermissionCode.PHARMACY_INVENTORY_RECEIVE_SELF: "Receive stock into own pharmacy's inventory",
    PermissionCode.PHARMACY_INVENTORY_ADJUST_SELF: "Adjust or reconcile own pharmacy's inventory",
    PermissionCode.PHARMACY_INVENTORY_QUARANTINE_SELF: "Quarantine own pharmacy's inventory batches",
    # Pharmacies: back office
    PermissionCode.PHARMACY_SEARCH: "Search pharmacies (back office)",
    PermissionCode.PHARMACY_READ: "Read any pharmacy's detail (back office)",
    PermissionCode.PHARMACY_SUSPEND: "Suspend a pharmacy or branch (back office)",
    PermissionCode.PHARMACY_REINSTATE: "Reinstate a suspended pharmacy or branch (back office)",
    PermissionCode.PHARMACY_LISTING_MODERATE: "Approve or reject a pharmacy listing (back office)",
    # Orders: customer self-service
    PermissionCode.ORDER_CHECKOUT_CREATE_SELF: "Create a checkout session for own purchase",
    PermissionCode.ORDER_CHECKOUT_READ_SELF: "Read own checkout session",
    PermissionCode.ORDER_CHECKOUT_UPDATE_SELF: "Modify own checkout session before submission",
    PermissionCode.ORDER_CREATE_SELF: "Submit a checkout to place an order",
    PermissionCode.ORDER_READ_SELF: "Read own orders",
    PermissionCode.ORDER_ACTION_RESOLVE_SELF: "Resolve a required action on own order",
    PermissionCode.ORDER_PAYMENT_INITIATE_SELF: "Initiate payment for own order",
    PermissionCode.ORDER_CANCEL_SELF: "Cancel own order or seller order",
    PermissionCode.ORDER_RETURN_REQUEST_SELF: "Request a return on own order",
    PermissionCode.ORDER_DISPUTE_CREATE_SELF: "Open a dispute on own order",
    # Orders: seller/pharmacy operations
    PermissionCode.SELLER_ORDER_SEARCH: "Search own pharmacy's seller orders",
    PermissionCode.SELLER_ORDER_READ: "Read own pharmacy's seller order detail",
    PermissionCode.SELLER_ORDER_ACCEPT: "Accept a seller order",
    PermissionCode.SELLER_ORDER_REJECT: "Reject a seller order",
    PermissionCode.SELLER_ORDER_CHANGE_PROPOSE: "Propose a change to a seller order",
    PermissionCode.SELLER_ORDER_CANCELLATION_REQUEST: "Request cancellation of a seller order",
    PermissionCode.SELLER_ORDER_RETURN_REVIEW: "Review a return request on a seller order",
    PermissionCode.SELLER_ORDER_TIMELINE_READ: "Read a seller order's timeline",
    # Orders: back office
    PermissionCode.ORDER_SEARCH: "Search orders (back office)",
    PermissionCode.ORDER_READ: "Read any order's detail (back office)",
    PermissionCode.ORDER_SENSITIVE_READ: "Read sensitive order fields (back office)",
    PermissionCode.ORDER_TIMELINE_READ: "Read any order's timeline (back office)",
    PermissionCode.ORDER_SAGA_READ: "Read order saga/workflow state (back office)",
    PermissionCode.ORDER_OPERATION_RETRY: "Retry a failed order operation (back office)",
    PermissionCode.ORDER_CANCEL_OVERRIDE: "Cancel an order operationally (back office)",
    PermissionCode.ORDER_REFUND_REQUEST: "Request a refund on an order (back office)",
    PermissionCode.ORDER_RETURN_OVERRIDE: "Override a return decision (back office)",
    PermissionCode.ORDER_DISPUTE_MANAGE: "Manage an order dispute (back office)",
    PermissionCode.ORDER_CORRECT: "Apply an administrative correction to an order (back office)",
    PermissionCode.ORDER_RECONCILE: "Reconcile an order against authoritative modules (back office)",
    PermissionCode.ORDER_EXPORT: "Export order data (back office)",
    PermissionCode.ORDER_AUDIT_READ: "Read order audit history (back office)",
    # Nutrition: professional self-service
    PermissionCode.NUTRITION_ENGAGEMENT_CREATE: "Create a nutrition engagement as primary nutritionist",
    PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF: "Read a nutrition engagement one is party to",
    PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF: "Update/pause/complete/terminate own nutrition engagement",
    PermissionCode.NUTRITION_ASSESSMENT_MANAGE_SELF: "Create, record facts on, and complete a nutrition assessment",
    PermissionCode.NUTRITION_GOAL_MANAGE_SELF: "Create, update, and change status of a nutrition goal",
    PermissionCode.NUTRITION_MEASUREMENT_RECORD_SELF: "Record a professional nutrition measurement",
    PermissionCode.NUTRITION_CALCULATION_REVIEW_SELF: "Review or override a nutrition calculation result",
    PermissionCode.NUTRITION_PLAN_CREATE_SELF: "Create a nutrition plan",
    PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF: "Update a draft nutrition plan version",
    PermissionCode.NUTRITION_PLAN_REVIEW_SELF: "Submit a nutrition plan version for review",
    PermissionCode.NUTRITION_PLAN_PUBLISH_SELF: "Publish a nutrition plan version",
    PermissionCode.NUTRITION_PLAN_ASSIGN_SELF: "Assign a published nutrition plan version",
    PermissionCode.NUTRITION_PLAN_WITHDRAW_SELF: "Withdraw a nutrition plan version",
    PermissionCode.NUTRITION_RECIPE_MANAGE_SELF: "Create and publish nutrition recipe templates",
    PermissionCode.NUTRITION_PROGRESS_REVIEW_SELF: "Create and finalise a nutrition progress review",
    PermissionCode.NUTRITION_SAFETY_FLAG_MANAGE_SELF: "Raise/acknowledge/resolve a nutrition safety flag",
    PermissionCode.NUTRITION_REFERRAL_CREATE_SELF: "Issue a nutrition clinical referral",
    PermissionCode.NUTRITION_NOTE_MANAGE_SELF: "Manage private nutrition professional notes",
    # Nutrition: patient self-service
    PermissionCode.NUTRITION_PLAN_READ_SELF: "Read own assigned nutrition plan",
    PermissionCode.NUTRITION_PLAN_ACKNOWLEDGE_SELF: "Acknowledge own assigned nutrition plan",
    PermissionCode.NUTRITION_GOAL_READ_SELF: "Read own nutrition goals",
    PermissionCode.NUTRITION_MEAL_LOG_MANAGE_SELF: "Submit and correct own meal logs",
    PermissionCode.NUTRITION_ADHERENCE_MANAGE_SELF: "Record own adherence entries",
    PermissionCode.NUTRITION_MEASUREMENT_SUBMIT_SELF: "Submit own self-reported nutrition measurement",
    PermissionCode.NUTRITION_PROGRESS_READ_SELF: "Read own nutrition progress",
    PermissionCode.NUTRITION_SHOPPING_LIST_READ_SELF: "Read own generated shopping lists",
    PermissionCode.NUTRITION_SHARING_MANAGE_SELF: "Manage own nutrition sharing grants",
    # Nutrition: back office
    PermissionCode.NUTRITION_ENGAGEMENT_SEARCH: "Search nutrition engagements (back office)",
    PermissionCode.NUTRITION_ENGAGEMENT_READ: "Read any nutrition engagement's detail (back office)",
    PermissionCode.NUTRITION_PROVIDER_ACTIVITY_READ: "Read a nutritionist's activity summary (back office)",
    PermissionCode.NUTRITION_PLAN_TEMPLATE_MODERATE: "Moderate a nutrition plan/recipe template (back office)",
    PermissionCode.NUTRITION_SAFETY_CASE_READ: "Read nutrition safety cases (back office)",
    PermissionCode.NUTRITION_SAFETY_CASE_ASSIGN: "Assign a nutrition safety case (back office)",
    PermissionCode.NUTRITION_ADMIN_CORRECT: "Apply an administrative correction to nutrition data (back office)",
    PermissionCode.NUTRITION_AUDIT_READ: "Read nutrition audit history (back office)",
    PermissionCode.NUTRITION_EXPORT: "Export nutrition data (back office)",
}

# Every authenticated user gets these regardless of role — anyone might
# start an onboarding application (a patient becoming a doctor, an
# existing doctor adding a nutrition credential, etc.), so these are not
# gated by a specific applicant-type role the way approval/review
# permissions are. The Appointments self-service permissions join this set
# for the same reason: a doctor or back-office agent can just as easily be
# booking an appointment as a patient, for themself or a dependant, as any
# other authenticated user.
BASE_PERMISSIONS = {
    PermissionCode.USER_SELF_READ,
    PermissionCode.USER_SELF_UPDATE,
    PermissionCode.SESSION_SELF_REVOKE,
    PermissionCode.ONBOARDING_APPLICATION_READ_SELF,
    PermissionCode.ONBOARDING_APPLICATION_UPDATE_SELF,
    PermissionCode.ONBOARDING_APPLICATION_SUBMIT_SELF,
    PermissionCode.ONBOARDING_DOCUMENT_MANAGE_SELF,
    PermissionCode.ONBOARDING_INFORMATION_REQUEST_READ_SELF,
    PermissionCode.ONBOARDING_INFORMATION_REQUEST_RESPOND_SELF,
    PermissionCode.ONBOARDING_APPLICATION_WITHDRAW_SELF,
    PermissionCode.APPOINTMENT_AVAILABILITY_SEARCH,
    PermissionCode.APPOINTMENT_HOLD_CREATE,
    PermissionCode.APPOINTMENT_HOLD_RELEASE_SELF,
    PermissionCode.APPOINTMENT_BOOK_SELF,
    PermissionCode.APPOINTMENT_READ_SELF,
    PermissionCode.APPOINTMENT_RESCHEDULE_SELF,
    PermissionCode.APPOINTMENT_CANCEL_SELF,
    PermissionCode.APPOINTMENT_CHECK_IN_SELF,
    PermissionCode.APPOINTMENT_WAITLIST_MANAGE_SELF,
    PermissionCode.CONSULTATION_READ_SELF,
    PermissionCode.CONSULTATION_CONSENT_MANAGE_SELF,
    PermissionCode.CONSULTATION_JOIN_SELF,
    PermissionCode.CONSULTATION_MESSAGE_SELF,
    PermissionCode.CONSULTATION_ATTACHMENT_MANAGE_SELF,
    PermissionCode.CONSULTATION_SUMMARY_READ_SELF,
    PermissionCode.CONSULTATION_PARTICIPANT_ACCEPT_SELF,
    # Screening self-service joins BASE_PERMISSIONS for the same reason as
    # Appointments' own self-service grants above: anyone might complete a
    # pre-consultation screening as a patient, regardless of their other roles.
    PermissionCode.SCREENING_RESULT_READ_SELF,
    PermissionCode.SCREENING_EMERGENCY_ACKNOWLEDGE_SELF,
    # Screening runtime self-service joins BASE_PERMISSIONS for the same
    # reason — anyone might be assigned and complete a screening
    # questionnaire as a patient, regardless of their other roles.
    PermissionCode.SCREENING_ASSIGNMENT_READ_SELF,
    PermissionCode.SCREENING_SESSION_START_SELF,
    PermissionCode.SCREENING_SESSION_READ_SELF,
    PermissionCode.SCREENING_ANSWER_WRITE_SELF,
    PermissionCode.SCREENING_FILE_UPLOAD_SELF,
    PermissionCode.SCREENING_SESSION_SUBMIT_SELF,
    # Prescriptions self-service joins BASE_PERMISSIONS for the same reason
    # as Consultations/Screening above — anyone might be the patient on a
    # prescription regardless of their other roles. These same codes also
    # gate the *prescriber's* own-prescription reads/decisions (spec 19.2
    # and 19.3 literally reuse PRESCRIPTION_READ_SELF/
    # PRESCRIPTION_FULFILMENT_READ_SELF/PRESCRIPTION_SUBSTITUTION_DECIDE_SELF
    # for both roles), so DOCTOR needs them too — already covered since
    # DOCTOR's grant below starts from BASE_PERMISSIONS.
    PermissionCode.PRESCRIPTION_READ_SELF,
    PermissionCode.PRESCRIPTION_DOCUMENT_READ_SELF,
    PermissionCode.PRESCRIPTION_ACCESS_GRANT_SELF,
    PermissionCode.PRESCRIPTION_ACCESS_REVOKE_SELF,
    PermissionCode.PRESCRIPTION_SUBSTITUTION_DECIDE_SELF,
    PermissionCode.PRESCRIPTION_FULFILMENT_READ_SELF,
}

# Reviewer-level onboarding permissions (spec 25.2) — granted to reviewers
# AND approvers (an approver can also review), but deliberately NOT
# bundled with approval permissions below.
ONBOARDING_REVIEWER_PERMISSIONS = {
    PermissionCode.ONBOARDING_APPLICATION_SEARCH,
    PermissionCode.ONBOARDING_APPLICATION_READ,
    PermissionCode.ONBOARDING_APPLICATION_ASSIGN,
    PermissionCode.ONBOARDING_APPLICATION_CLAIM,
    PermissionCode.ONBOARDING_REVIEW_START,
    PermissionCode.ONBOARDING_CHECKLIST_UPDATE,
    PermissionCode.ONBOARDING_DOCUMENT_REVIEW,
    PermissionCode.ONBOARDING_VERIFICATION_EXECUTE,
    PermissionCode.ONBOARDING_INFORMATION_REQUEST,
    PermissionCode.ONBOARDING_REVIEW_COMPLETE,
    PermissionCode.ONBOARDING_RISK_FLAG_MANAGE,
}

# Approval-level onboarding permissions (spec 25.3). Per spec 16.1's
# maker-checker rule, the final approver must not be the initial
# reviewer — reflected here by BACK_OFFICE_REVIEWER never receiving
# these, only BACK_OFFICE_APPROVER and PLATFORM_ADMIN. The application
# layer also re-checks this at decision time (spec: "must verify the
# maker-checker rule at decision time, not only in the user interface"),
# since permission alone can't tell two BACK_OFFICE_APPROVER users apart.
ONBOARDING_APPROVER_PERMISSIONS = {
    PermissionCode.ONBOARDING_APPLICATION_APPROVE,
    PermissionCode.ONBOARDING_APPLICATION_CONDITIONALLY_APPROVE,
    PermissionCode.ONBOARDING_APPLICATION_REJECT,
    PermissionCode.ONBOARDING_APPLICANT_SUSPEND,
    PermissionCode.ONBOARDING_APPLICANT_REINSTATE,
}

# Providers: self-service (spec 32.1) — granted only to the roles that can
# actually hold a provider profile, unlike BASE_PERMISSIONS' onboarding
# self-service grants (which any authenticated user gets, since anyone
# might start an onboarding application).
PROVIDER_SELF_PERMISSIONS = {
    PermissionCode.PROVIDER_PROFILE_READ_SELF,
    PermissionCode.PROVIDER_PROFILE_UPDATE_SELF,
    PermissionCode.PROVIDER_REGISTRATION_MANAGE_SELF,
    PermissionCode.PROVIDER_QUALIFICATION_MANAGE_SELF,
    PermissionCode.PROVIDER_SPECIALITY_MANAGE_SELF,
    PermissionCode.PROVIDER_LANGUAGE_MANAGE_SELF,
    PermissionCode.PROVIDER_SERVICE_MANAGE_SELF,
    PermissionCode.PROVIDER_LOCATION_MANAGE_SELF,
    PermissionCode.PROVIDER_AFFILIATION_MANAGE_SELF,
    PermissionCode.PROVIDER_PUBLICATION_MANAGE_SELF,
}

# Providers: back office (spec 32.3) plus the institution-confirmation
# stand-in (spec 32.4, 17.7). Unlike Onboarding's reviewer/approver split,
# the Providers spec doesn't define its own maker-checker distinction for
# these, so both back-office roles get the full set; PLATFORM_ADMIN
# already gets everything via `set(PermissionCode)` below.
PROVIDER_BACKOFFICE_PERMISSIONS = {
    PermissionCode.PROVIDER_SEARCH,
    PermissionCode.PROVIDER_READ,
    PermissionCode.PROVIDER_CORRECT,
    PermissionCode.PROVIDER_HIDE,
    PermissionCode.PROVIDER_SUSPEND,
    PermissionCode.PROVIDER_REINSTATE,
    PermissionCode.PROVIDER_STATUS_HISTORY_READ,
    PermissionCode.PROVIDER_PUBLICATION_HISTORY_READ,
    PermissionCode.PROVIDER_AFFILIATION_CONFIRM,
    PermissionCode.PROVIDER_AFFILIATION_REJECT,
}

# Appointments: provider self-service (spec 31.2) — unlike
# PROVIDER_SELF_PERMISSIONS (profile-building, granted to applicants too),
# these are scoped to *approved* DOCTOR/NUTRITIONIST only: an applicant
# pending approval has no business managing a live schedule or accepting
# real bookings yet.
PROVIDER_APPOINTMENT_PERMISSIONS = {
    PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF,
    PermissionCode.PROVIDER_APPOINTMENT_READ_SELF,
    PermissionCode.PROVIDER_APPOINTMENT_ACCEPT_SELF,
    PermissionCode.PROVIDER_APPOINTMENT_DECLINE_SELF,
    PermissionCode.PROVIDER_APPOINTMENT_RESCHEDULE_SELF,
    PermissionCode.PROVIDER_APPOINTMENT_CANCEL_SELF,
    PermissionCode.PROVIDER_APPOINTMENT_CHECK_IN_SELF,
    PermissionCode.PROVIDER_APPOINTMENT_ATTENDANCE_UPDATE_SELF,
}

# Appointments: back office (spec 31.3) — spec doesn't define its own
# reviewer/approver split for these actions either, same reasoning as
# PROVIDER_BACKOFFICE_PERMISSIONS above.
APPOINTMENT_BACKOFFICE_PERMISSIONS = {
    PermissionCode.APPOINTMENT_SEARCH,
    PermissionCode.APPOINTMENT_READ,
    PermissionCode.APPOINTMENT_CREATE_MANUAL,
    PermissionCode.APPOINTMENT_CONFIRM_OVERRIDE,
    PermissionCode.APPOINTMENT_CANCEL_OVERRIDE,
    PermissionCode.APPOINTMENT_STATUS_CORRECT,
    PermissionCode.PROVIDER_TIME_BLOCK,
    PermissionCode.APPOINTMENT_AUDIT_READ,
}

# Screening evaluation: provider (spec section 20) — scoped to *approved*
# DOCTOR/NUTRITIONIST only, same reasoning as PROVIDER_APPOINTMENT_PERMISSIONS.
SCREENING_PROVIDER_PERMISSIONS = {
    PermissionCode.SCREENING_REVIEW_QUEUE_READ_SELF,
    PermissionCode.SCREENING_REVIEW_READ_SELF,
    PermissionCode.SCREENING_REVIEW_START_SELF,
    PermissionCode.SCREENING_REVIEW_COMPLETE_SELF,
}

# Screening evaluation: back office (spec section 20) — no reviewer/approver
# split defined for these either, same reasoning as
# APPOINTMENT_BACKOFFICE_PERMISSIONS.
SCREENING_BACKOFFICE_PERMISSIONS = {
    PermissionCode.SCREENING_EVALUATION_SEARCH,
    PermissionCode.SCREENING_EVALUATION_RETRY,
    PermissionCode.SCREENING_EVALUATION_AUDIT_READ,
    PermissionCode.SCREENING_REVIEW_REASSIGN,
}

# Screening runtime: assignment creation for provider-initiated screenings
# (agent-2 spec section 15 — "Providers ... may create assignments for
# pre-consultation intake, follow-up assessment, ...").
SCREENING_RUNTIME_PROVIDER_PERMISSIONS = {
    PermissionCode.SCREENING_ASSIGNMENT_CREATE,
}

# Screening runtime: back office (agent-2 spec section 22) — no reviewer/
# approver split defined here either, same reasoning as
# APPOINTMENT_BACKOFFICE_PERMISSIONS.
SCREENING_RUNTIME_BACKOFFICE_PERMISSIONS = {
    PermissionCode.SCREENING_ASSIGNMENT_CREATE,
    PermissionCode.SCREENING_ASSIGNMENT_CANCEL,
    PermissionCode.SCREENING_RESPONSE_SNAPSHOT_READ_CLINICAL,
}

# Screening definitions (agent-1 spec section 18): provider authoring —
# drafting-only, no live-data risk, so applicants get it too, same
# reasoning as PROVIDER_SELF_PERMISSIONS (unlike the approved-only
# PROVIDER_APPOINTMENT_PERMISSIONS).
SCREENING_DEFINITIONS_PROVIDER_PERMISSIONS = {
    PermissionCode.SCREENING_TEMPLATE_CREATE_SELF,
    PermissionCode.SCREENING_TEMPLATE_READ_SELF,
    PermissionCode.SCREENING_TEMPLATE_UPDATE_SELF,
    PermissionCode.SCREENING_TEMPLATE_SUBMIT_SELF,
}

# Screening definitions: platform authoring/review — drafting platform
# content and reviewing it is one job, granted to both back-office roles
# (an approver can also review, same as Onboarding's own reviewer/approver
# split).
SCREENING_DEFINITIONS_REVIEWER_PERMISSIONS = {
    PermissionCode.SCREENING_TEMPLATE_CREATE_PLATFORM,
    PermissionCode.SCREENING_TEMPLATE_UPDATE_PLATFORM,
    PermissionCode.SCREENING_TEMPLATE_REVIEW,
}

# Screening definitions: approval/publication — maker-checker separation
# (spec 5.4: the author must not approve their own template). Deliberately
# NOT granted to BACK_OFFICE_REVIEWER, only BACK_OFFICE_APPROVER, mirroring
# ONBOARDING_APPROVER_PERMISSIONS' exact split.
SCREENING_DEFINITIONS_APPROVER_PERMISSIONS = {
    PermissionCode.SCREENING_TEMPLATE_APPROVE,
    PermissionCode.SCREENING_TEMPLATE_PUBLISH,
    PermissionCode.SCREENING_TEMPLATE_RETIRE,
}

# Consultations: assigned provider (spec section 29.3) — scoped to
# *approved* DOCTOR/NUTRITIONIST only, same reasoning as
# PROVIDER_APPOINTMENT_PERMISSIONS (an applicant has no live encounters).
# Prescribing authority within CONSULTATION_PRESCRIPTION_REQUEST is a
# business-rule check inside the service layer (nutritionists get the
# permission but a nutritionist's request is rejected there), not an RBAC
# split — see `application/outcome_orchestration_service.py`.
CONSULTATION_PROVIDER_PERMISSIONS = {
    PermissionCode.CONSULTATION_READ_ASSIGNED,
    PermissionCode.CONSULTATION_JOIN_ASSIGNED,
    PermissionCode.CONSULTATION_START_ASSIGNED,
    PermissionCode.CONSULTATION_COMPLETE_ASSIGNED,
    PermissionCode.CONSULTATION_MESSAGE_ASSIGNED,
    PermissionCode.CONSULTATION_NOTE_READ_ASSIGNED,
    PermissionCode.CONSULTATION_NOTE_WRITE_ASSIGNED,
    PermissionCode.CONSULTATION_NOTE_SIGN_ASSIGNED,
    PermissionCode.CONSULTATION_DIAGNOSIS_MANAGE_ASSIGNED,
    PermissionCode.CONSULTATION_OBSERVATION_MANAGE_ASSIGNED,
    PermissionCode.CONSULTATION_ATTACHMENT_MANAGE_ASSIGNED,
    PermissionCode.CONSULTATION_PARTICIPANT_INVITE_ASSIGNED,
    PermissionCode.CONSULTATION_RECORDING_MANAGE_ASSIGNED,
    PermissionCode.CONSULTATION_PRESCRIPTION_REQUEST,
    PermissionCode.CONSULTATION_REFERRAL_REQUEST,
    PermissionCode.CONSULTATION_EMERGENCY_ESCALATE,
}

# Consultations: back office (spec 29.3) — CONSULTATION_FORCE_TERMINATE and
# CONSULTATION_INCIDENT_MANAGE are deliberately APPROVER-only (spec 14.5:
# forced termination "requires elevated permission"), mirroring
# ONBOARDING_APPROVER_PERMISSIONS' reviewer/approver split.
CONSULTATION_BACKOFFICE_PERMISSIONS = {
    PermissionCode.CONSULTATION_SEARCH,
    PermissionCode.CONSULTATION_OPERATIONAL_READ,
}
CONSULTATION_BACKOFFICE_APPROVER_PERMISSIONS = CONSULTATION_BACKOFFICE_PERMISSIONS | {
    PermissionCode.CONSULTATION_PROVISIONING_RETRY,
    PermissionCode.CONSULTATION_FORCE_TERMINATE,
    PermissionCode.CONSULTATION_INCIDENT_MANAGE,
}

# Prescriptions: prescriber (spec 19.2) — restricted to DOCTOR only, not
# NUTRITIONIST. Unlike Consultations' CONSULTATION_PRESCRIPTION_REQUEST
# (granted to both provider types, with the DOCTOR-only restriction
# enforced deep in `outcome_orchestration_service`'s business rule), this
# module is the real prescribing authority itself, so the RBAC grant
# mirrors `app.modules.prescriptions.domain.enums.PRESCRIBING_PROVIDER_TYPES`
# directly — a nutritionist gets a clean 403 at the permission check
# rather than reaching a deeper domain error.
PRESCRIPTION_PROVIDER_PERMISSIONS = {
    PermissionCode.PRESCRIPTION_CREATE_SELF,
    PermissionCode.PRESCRIPTION_UPDATE_DRAFT_SELF,
    PermissionCode.PRESCRIPTION_VALIDATE_SELF,
    PermissionCode.PRESCRIPTION_SAFETY_ACKNOWLEDGE_SELF,
    PermissionCode.PRESCRIPTION_SAFETY_OVERRIDE_SELF,
    PermissionCode.PRESCRIPTION_ISSUE_SELF,
    PermissionCode.PRESCRIPTION_AMEND_SELF,
    PermissionCode.PRESCRIPTION_RENEW_SELF,
    PermissionCode.PRESCRIPTION_CANCEL_SELF,
    PermissionCode.PRESCRIPTION_CLARIFICATION_RESPOND_SELF,
}

# Prescriptions: pharmacy (spec 19.4) — granted to PHARMACY_ADMIN.
PRESCRIPTION_PHARMACY_PERMISSIONS = {
    PermissionCode.PRESCRIPTION_VERIFY,
    PermissionCode.PRESCRIPTION_PHARMACY_REVIEW,
    PermissionCode.PRESCRIPTION_CLARIFICATION_REQUEST,
    PermissionCode.PRESCRIPTION_SUBSTITUTION_PROPOSE,
    PermissionCode.PRESCRIPTION_DISPENSE_CLAIM_CREATE,
    PermissionCode.PRESCRIPTION_DISPENSE_CLAIM_RELEASE,
    PermissionCode.PRESCRIPTION_DISPENSATION_RECORD,
    PermissionCode.PRESCRIPTION_DISPENSATION_REVERSE,
    PermissionCode.PRESCRIPTION_FULFILMENT_READ,
}

# Prescriptions: back office (spec 19.5) — void/block/unblock/reversal-
# approval/security-investigate are deliberately APPROVER-only, same
# reviewer/approver split as Consultations' own back-office permissions.
PRESCRIPTION_BACKOFFICE_PERMISSIONS = {
    PermissionCode.PRESCRIPTION_SEARCH,
    PermissionCode.PRESCRIPTION_READ_RESTRICTED,
    PermissionCode.PRESCRIPTION_AUDIT_READ,
}
PRESCRIPTION_BACKOFFICE_APPROVER_PERMISSIONS = PRESCRIPTION_BACKOFFICE_PERMISSIONS | {
    PermissionCode.PRESCRIPTION_VOID,
    PermissionCode.PRESCRIPTION_DISPENSING_BLOCK,
    PermissionCode.PRESCRIPTION_DISPENSING_UNBLOCK,
    PermissionCode.PRESCRIPTION_DISPENSATION_REVERSAL_APPROVE,
    PermissionCode.PRESCRIPTION_SECURITY_INVESTIGATE,
    # Both trust-anchor-creating (a registered pharmacist gains real
    # dispensing authority) or safety-critical (an automatic dispensing
    # block across every affected prescription) — approver-only, same as
    # void/block/unblock above.
    PermissionCode.PRESCRIPTION_PHARMACY_DIRECTORY_MANAGE,
    PermissionCode.PRESCRIPTION_MEDICATION_RECALL_MANAGE,
}

# Pharmacies: self-service (spec 23.2) — granted to PHARMACY_ADMIN. Branch-
# and role-level scoping within a pharmacy (owner/branch manager/pharmacist/
# inventory manager/...) is enforced by the module's own
# `pharmacy_staff_assignments` table, not by finer-grained Identity roles —
# same "Identity owns platform roles, the module owns operational
# membership" split spec section 6.3 documents.
PHARMACY_SELF_PERMISSIONS = {
    PermissionCode.PHARMACY_PROFILE_READ_SELF,
    PermissionCode.PHARMACY_PROFILE_UPDATE_SELF,
    PermissionCode.PHARMACY_BRANCH_READ_SELF,
    PermissionCode.PHARMACY_BRANCH_MANAGE_SELF,
    PermissionCode.PHARMACY_STAFF_READ_SELF,
    PermissionCode.PHARMACY_STAFF_MANAGE_SELF,
    PermissionCode.PHARMACY_LISTING_READ_SELF,
    PermissionCode.PHARMACY_LISTING_CREATE_SELF,
    PermissionCode.PHARMACY_LISTING_UPDATE_SELF,
    PermissionCode.PHARMACY_LISTING_ACTIVATE_SELF,
    PermissionCode.PHARMACY_LISTING_ARCHIVE_SELF,
    PermissionCode.PHARMACY_PRICE_MANAGE_SELF,
    PermissionCode.PHARMACY_IMPORT_MANAGE_SELF,
    PermissionCode.PHARMACY_INVENTORY_READ_SELF,
    PermissionCode.PHARMACY_INVENTORY_RECEIVE_SELF,
    PermissionCode.PHARMACY_INVENTORY_ADJUST_SELF,
    PermissionCode.PHARMACY_INVENTORY_QUARANTINE_SELF,
}

# Pharmacies: back office (spec 23.4) — read/search granted to reviewers,
# suspend/reinstate/moderate reserved for approvers, same reviewer/approver
# split as every other module's back-office permissions here.
PHARMACY_BACKOFFICE_PERMISSIONS = {
    PermissionCode.PHARMACY_SEARCH,
    PermissionCode.PHARMACY_READ,
}
PHARMACY_BACKOFFICE_APPROVER_PERMISSIONS = PHARMACY_BACKOFFICE_PERMISSIONS | {
    PermissionCode.PHARMACY_SUSPEND,
    PermissionCode.PHARMACY_REINSTATE,
    PermissionCode.PHARMACY_LISTING_MODERATE,
}

# Orders: customer self-service (Orders spec 20.1) — granted only to
# PATIENT, not folded into BASE_PERMISSIONS, matching how pharmacy
# self-service permissions are scoped to PHARMACY_ADMIN rather than
# everyone: buying medicine is a patient/consumer action, not a universal
# platform action every role needs.
ORDER_CUSTOMER_PERMISSIONS = {
    PermissionCode.ORDER_CHECKOUT_CREATE_SELF,
    PermissionCode.ORDER_CHECKOUT_READ_SELF,
    PermissionCode.ORDER_CHECKOUT_UPDATE_SELF,
    PermissionCode.ORDER_CREATE_SELF,
    PermissionCode.ORDER_READ_SELF,
    PermissionCode.ORDER_ACTION_RESOLVE_SELF,
    PermissionCode.ORDER_PAYMENT_INITIATE_SELF,
    PermissionCode.ORDER_CANCEL_SELF,
    PermissionCode.ORDER_RETURN_REQUEST_SELF,
    PermissionCode.ORDER_DISPUTE_CREATE_SELF,
}

# Orders: seller/pharmacy operations (spec 20.2) — granted to
# PHARMACY_ADMIN alongside its existing pharmacy-management permissions.
# Branch scoping is enforced the same way as Pharmacies' own self-service
# routes: via the caller's active `pharmacy_staff_assignments` row, not a
# finer-grained Identity role.
ORDER_SELLER_PERMISSIONS = {
    PermissionCode.SELLER_ORDER_SEARCH,
    PermissionCode.SELLER_ORDER_READ,
    PermissionCode.SELLER_ORDER_ACCEPT,
    PermissionCode.SELLER_ORDER_REJECT,
    PermissionCode.SELLER_ORDER_CHANGE_PROPOSE,
    PermissionCode.SELLER_ORDER_CANCELLATION_REQUEST,
    PermissionCode.SELLER_ORDER_RETURN_REVIEW,
    PermissionCode.SELLER_ORDER_TIMELINE_READ,
}

# Orders: back office (spec 20.3) — same reviewer/approver split as every
# other module's back-office permissions here.
ORDER_BACKOFFICE_PERMISSIONS = {
    PermissionCode.ORDER_SEARCH,
    PermissionCode.ORDER_READ,
    PermissionCode.ORDER_TIMELINE_READ,
    PermissionCode.ORDER_SAGA_READ,
    PermissionCode.ORDER_AUDIT_READ,
}
ORDER_BACKOFFICE_APPROVER_PERMISSIONS = ORDER_BACKOFFICE_PERMISSIONS | {
    PermissionCode.ORDER_SENSITIVE_READ,
    PermissionCode.ORDER_OPERATION_RETRY,
    PermissionCode.ORDER_CANCEL_OVERRIDE,
    PermissionCode.ORDER_REFUND_REQUEST,
    PermissionCode.ORDER_RETURN_OVERRIDE,
    PermissionCode.ORDER_DISPUTE_MANAGE,
    PermissionCode.ORDER_CORRECT,
    PermissionCode.ORDER_RECONCILE,
    PermissionCode.ORDER_EXPORT,
}

# Nutrition: professional self-service (Nutrition spec 6.1) — granted only
# to NUTRITIONIST (spec 2.1: "Only an active, verified, appropriately
# authorised nutrition professional" may author engagements/plans — a
# DOCTOR does not get this bundle, mirroring how PRESCRIPTION_PROVIDER_
# PERMISSIONS is DOCTOR-only and NUTRITIONIST doesn't get it back).
NUTRITION_PROVIDER_PERMISSIONS = {
    PermissionCode.NUTRITION_ENGAGEMENT_CREATE,
    PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF,
    PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF,
    PermissionCode.NUTRITION_ASSESSMENT_MANAGE_SELF,
    PermissionCode.NUTRITION_GOAL_MANAGE_SELF,
    PermissionCode.NUTRITION_MEASUREMENT_RECORD_SELF,
    PermissionCode.NUTRITION_CALCULATION_REVIEW_SELF,
    PermissionCode.NUTRITION_PLAN_CREATE_SELF,
    PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF,
    PermissionCode.NUTRITION_PLAN_REVIEW_SELF,
    PermissionCode.NUTRITION_PLAN_PUBLISH_SELF,
    PermissionCode.NUTRITION_PLAN_ASSIGN_SELF,
    PermissionCode.NUTRITION_PLAN_WITHDRAW_SELF,
    PermissionCode.NUTRITION_RECIPE_MANAGE_SELF,
    PermissionCode.NUTRITION_PROGRESS_REVIEW_SELF,
    PermissionCode.NUTRITION_SAFETY_FLAG_MANAGE_SELF,
    PermissionCode.NUTRITION_REFERRAL_CREATE_SELF,
    PermissionCode.NUTRITION_NOTE_MANAGE_SELF,
}

# Nutrition: patient self-service (Nutrition spec 6.2) — granted to PATIENT
# alongside ORDER_CUSTOMER_PERMISSIONS, same "not everyone, just the
# consumer-facing role" scoping as Orders' own customer bundle.
NUTRITION_PATIENT_PERMISSIONS = {
    PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF,
    PermissionCode.NUTRITION_PLAN_READ_SELF,
    PermissionCode.NUTRITION_PLAN_ACKNOWLEDGE_SELF,
    PermissionCode.NUTRITION_GOAL_READ_SELF,
    PermissionCode.NUTRITION_MEAL_LOG_MANAGE_SELF,
    PermissionCode.NUTRITION_ADHERENCE_MANAGE_SELF,
    PermissionCode.NUTRITION_MEASUREMENT_SUBMIT_SELF,
    PermissionCode.NUTRITION_PROGRESS_READ_SELF,
    PermissionCode.NUTRITION_SHOPPING_LIST_READ_SELF,
    PermissionCode.NUTRITION_SHARING_MANAGE_SELF,
}

# Nutrition: back office (spec 6.3) — same reviewer/approver split as every
# other module's back-office permissions here. Case-assignment and
# corrections are approver-only (maker-checker), matching Prescriptions'/
# Pharmacies'/Orders' identical split.
NUTRITION_BACKOFFICE_PERMISSIONS = {
    PermissionCode.NUTRITION_ENGAGEMENT_SEARCH,
    PermissionCode.NUTRITION_ENGAGEMENT_READ,
    PermissionCode.NUTRITION_PROVIDER_ACTIVITY_READ,
    PermissionCode.NUTRITION_SAFETY_CASE_READ,
    PermissionCode.NUTRITION_AUDIT_READ,
}
NUTRITION_BACKOFFICE_APPROVER_PERMISSIONS = NUTRITION_BACKOFFICE_PERMISSIONS | {
    PermissionCode.NUTRITION_PLAN_TEMPLATE_MODERATE,
    PermissionCode.NUTRITION_SAFETY_CASE_ASSIGN,
    PermissionCode.NUTRITION_ADMIN_CORRECT,
    PermissionCode.NUTRITION_EXPORT,
}

ROLE_PERMISSIONS: dict[RoleCode, set[PermissionCode]] = {
    RoleCode.PATIENT: BASE_PERMISSIONS | ORDER_CUSTOMER_PERMISSIONS | NUTRITION_PATIENT_PERMISSIONS,
    RoleCode.DOCTOR_APPLICANT: BASE_PERMISSIONS
    | PROVIDER_SELF_PERMISSIONS
    | SCREENING_DEFINITIONS_PROVIDER_PERMISSIONS,
    # DOCTOR alone also gets SCREENING_PRIORITY_OVERRIDE — the "elevated
    # clinical permission" spec 11.4 requires to downgrade an emergency
    # screening priority. NUTRITIONIST gets the base review permissions
    # but not this one; a deliberate clinical-authority distinction, not
    # an oversight.
    RoleCode.DOCTOR: BASE_PERMISSIONS
    | PROVIDER_SELF_PERMISSIONS
    | PROVIDER_APPOINTMENT_PERMISSIONS
    | SCREENING_PROVIDER_PERMISSIONS
    | SCREENING_RUNTIME_PROVIDER_PERMISSIONS
    | SCREENING_DEFINITIONS_PROVIDER_PERMISSIONS
    | CONSULTATION_PROVIDER_PERMISSIONS
    | PRESCRIPTION_PROVIDER_PERMISSIONS
    | {PermissionCode.SCREENING_PRIORITY_OVERRIDE},
    RoleCode.NUTRITIONIST_APPLICANT: BASE_PERMISSIONS
    | PROVIDER_SELF_PERMISSIONS
    | SCREENING_DEFINITIONS_PROVIDER_PERMISSIONS,
    RoleCode.NUTRITIONIST: BASE_PERMISSIONS
    | PROVIDER_SELF_PERMISSIONS
    | PROVIDER_APPOINTMENT_PERMISSIONS
    | SCREENING_PROVIDER_PERMISSIONS
    | SCREENING_RUNTIME_PROVIDER_PERMISSIONS
    | SCREENING_DEFINITIONS_PROVIDER_PERMISSIONS
    | CONSULTATION_PROVIDER_PERMISSIONS
    | NUTRITION_PROVIDER_PERMISSIONS,
    RoleCode.HOSPITAL_ADMIN: BASE_PERMISSIONS,
    RoleCode.PHARMACY_ADMIN: BASE_PERMISSIONS
    | PRESCRIPTION_PHARMACY_PERMISSIONS
    | PHARMACY_SELF_PERMISSIONS
    | ORDER_SELLER_PERMISSIONS,
    RoleCode.SUPPORT_AGENT: BASE_PERMISSIONS | {PermissionCode.USER_ADMIN_READ},
    RoleCode.BACK_OFFICE_REVIEWER: BASE_PERMISSIONS
    | {PermissionCode.USER_ADMIN_READ}
    | ONBOARDING_REVIEWER_PERMISSIONS
    | PROVIDER_BACKOFFICE_PERMISSIONS
    | APPOINTMENT_BACKOFFICE_PERMISSIONS
    | SCREENING_BACKOFFICE_PERMISSIONS
    | SCREENING_RUNTIME_BACKOFFICE_PERMISSIONS
    | SCREENING_DEFINITIONS_REVIEWER_PERMISSIONS
    | CONSULTATION_BACKOFFICE_PERMISSIONS
    | PRESCRIPTION_BACKOFFICE_PERMISSIONS
    | PHARMACY_BACKOFFICE_PERMISSIONS
    | ORDER_BACKOFFICE_PERMISSIONS
    | NUTRITION_BACKOFFICE_PERMISSIONS,
    # BACK_OFFICE_APPROVER alone also gets SCREENING_PRIORITY_OVERRIDE —
    # the "authorised clinical role" spec 12.3 requires before an
    # administrative escalation may change a clinical outcome.
    RoleCode.BACK_OFFICE_APPROVER: BASE_PERMISSIONS
    | {
        PermissionCode.USER_ADMIN_READ,
        PermissionCode.USER_ADMIN_SUSPEND,
        PermissionCode.USER_ADMIN_ACTIVATE,
        PermissionCode.ROLE_ASSIGN,
        PermissionCode.ROLE_REVOKE,
        PermissionCode.SESSION_ADMIN_REVOKE,
        PermissionCode.ONBOARDING_AUDIT_READ,
        PermissionCode.SCREENING_PRIORITY_OVERRIDE,
    }
    | ONBOARDING_REVIEWER_PERMISSIONS
    | ONBOARDING_APPROVER_PERMISSIONS
    | PROVIDER_BACKOFFICE_PERMISSIONS
    | APPOINTMENT_BACKOFFICE_PERMISSIONS
    | SCREENING_BACKOFFICE_PERMISSIONS
    | SCREENING_RUNTIME_BACKOFFICE_PERMISSIONS
    | SCREENING_DEFINITIONS_REVIEWER_PERMISSIONS
    | SCREENING_DEFINITIONS_APPROVER_PERMISSIONS
    | CONSULTATION_BACKOFFICE_APPROVER_PERMISSIONS
    | PRESCRIPTION_BACKOFFICE_APPROVER_PERMISSIONS
    | PHARMACY_BACKOFFICE_APPROVER_PERMISSIONS
    | ORDER_BACKOFFICE_APPROVER_PERMISSIONS
    | NUTRITION_BACKOFFICE_APPROVER_PERMISSIONS,
    RoleCode.PLATFORM_ADMIN: BASE_PERMISSIONS | set(PermissionCode),
}


async def seed() -> None:
    session_factory = get_session_factory()
    async with session_factory() as session:
        existing_roles = {r.code: r for r in (await session.execute(select(Role))).scalars().all()}
        existing_permissions = {p.code: p for p in (await session.execute(select(Permission))).scalars().all()}

        for role_code, name in ROLE_DEFINITIONS.items():
            if role_code.value not in existing_roles:
                role = Role(code=role_code.value, name=name)
                session.add(role)
                existing_roles[role_code.value] = role
                print(f"+ role {role_code.value}")

        for perm_code, description in PERMISSION_DESCRIPTIONS.items():
            if perm_code.value not in existing_permissions:
                perm = Permission(code=perm_code.value, description=description)
                session.add(perm)
                existing_permissions[perm_code.value] = perm
                print(f"+ permission {perm_code.value}")

        await session.flush()  # populate IDs for newly-inserted rows

        existing_pairs = {
            (rp.role_id, rp.permission_id) for rp in (await session.execute(select(RolePermission))).scalars().all()
        }

        for role_code, perm_codes in ROLE_PERMISSIONS.items():
            role = existing_roles[role_code.value]
            for perm_code in perm_codes:
                perm = existing_permissions[perm_code.value]
                if (role.id, perm.id) not in existing_pairs:
                    session.add(RolePermission(role_id=role.id, permission_id=perm.id))
                    print(f"+ {role_code.value} -> {perm_code.value}")

        await session.commit()
        print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
