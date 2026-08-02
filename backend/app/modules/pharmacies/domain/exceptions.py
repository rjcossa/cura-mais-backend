"""Pharmacies module error codes mapped to HTTP status codes, following the
exact same pattern as `app.modules.providers.domain.exceptions.ProviderError`.

Scoped so far to what's actually implemented (sections 11-13: pharmacy/
branch/staff management, listings/prices/inventory/import, public
marketplace discovery). Cart/checkout/order/fulfilment codes (sections 14-16)
are added additively as those services are built — see the module's
handoff document for what's outstanding.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    # Pharmacy profile
    "PHARMACY_NOT_FOUND": (404, "The pharmacy was not found."),
    "PHARMACY_ALREADY_EXISTS": (409, "An operational pharmacy already exists for this onboarding application."),
    "PHARMACY_ONBOARDING_DATA_INCOMPLETE": (
        422,
        "The onboarding application does not have the data required to create a pharmacy record.",
    ),
    "PHARMACY_VERSION_CONFLICT": (409, "The pharmacy profile was modified elsewhere. Please refresh and try again."),
    "PHARMACY_NOT_ACTIVE": (409, "The pharmacy is not operationally active."),
    "PHARMACY_NOT_VERIFIED": (409, "The pharmacy is not verified."),
    "PHARMACY_SUSPENDED": (409, "The pharmacy is suspended."),
    "PHARMACY_APPROVAL_EXPIRED": (409, "The pharmacy's approval has expired."),
    # Branch
    "PHARMACY_BRANCH_NOT_FOUND": (404, "The pharmacy branch was not found."),
    "PHARMACY_BRANCH_ALREADY_EXISTS": (409, "A branch with this code already exists for this pharmacy."),
    "PHARMACY_BRANCH_VERSION_CONFLICT": (409, "The branch was modified elsewhere. Please refresh and try again."),
    "PHARMACY_BRANCH_NOT_ACTIVE": (409, "The branch is not active."),
    "PHARMACY_BRANCH_ACTIVATION_NOT_ALLOWED": (409, "This branch does not meet the preconditions for activation."),
    "PHARMACY_BRANCH_TIMEZONE_INVALID": (422, "The supplied time zone is not recognised."),
    # Staff
    "PHARMACY_STAFF_NOT_FOUND": (404, "The staff assignment was not found."),
    "PHARMACY_STAFF_ALREADY_ASSIGNED": (
        409,
        "This user already has an active assignment with this role at this scope.",
    ),
    "PHARMACY_STAFF_ROLE_INVALID": (422, "This assignment role is not recognised."),
    "PHARMACY_STAFF_USER_INVALID": (422, "The user does not exist or is not active."),
    "PHARMACY_STAFF_PROVIDER_INVALID": (422, "The professional-provider record does not exist or is not active."),
    "PHARMACY_ACCESS_DENIED": (403, "You are not authorised to act for this pharmacy or branch."),
    # Listing
    "PHARMACY_LISTING_NOT_FOUND": (404, "The listing was not found."),
    "PHARMACY_LISTING_ALREADY_EXISTS": (
        409,
        "A listing for this catalogue item, sale unit, and package size already exists at this branch.",
    ),
    "PHARMACY_LISTING_SKU_ALREADY_EXISTS": (409, "This seller SKU is already used at this branch."),
    "PHARMACY_LISTING_VERSION_CONFLICT": (409, "The listing was modified elsewhere. Please refresh and try again."),
    "PHARMACY_LISTING_NOT_EDITABLE": (409, "This listing field cannot be changed through this endpoint."),
    "PHARMACY_LISTING_ACTIVATION_NOT_ALLOWED": (409, "This listing does not meet the preconditions for activation."),
    "PHARMACY_LISTING_MODERATION_PENDING": (409, "This listing is still pending moderation."),
    "PHARMACY_CATALOGUE_ITEM_NOT_FOUND": (404, "The Medication Catalogue item was not found."),
    "PHARMACY_CATALOGUE_ITEM_NOT_ACTIVE": (422, "The Medication Catalogue item is not active or marketable."),
    # Price
    "PHARMACY_PRICE_INVALID": (422, "The price is invalid."),
    "PHARMACY_PRICE_NOT_FOUND": (404, "No current price exists for this listing and currency."),
    # Inventory
    "PHARMACY_INVENTORY_BALANCE_NOT_FOUND": (404, "No inventory balance exists for this listing."),
    "PHARMACY_INVENTORY_VERSION_CONFLICT": (
        409,
        "The inventory balance was modified elsewhere. Please refresh and try again.",
    ),
    "PHARMACY_INVENTORY_BATCH_NOT_FOUND": (404, "The inventory batch was not found."),
    "PHARMACY_INVENTORY_INSUFFICIENT": (409, "Insufficient stock is available for this operation."),
    "PHARMACY_INVENTORY_NEGATIVE_BALANCE": (422, "This adjustment would result in a negative balance."),
    "PHARMACY_INVENTORY_EXPIRY_INVALID": (422, "The product expiry date is invalid."),
    "PHARMACY_INVENTORY_ADJUSTMENT_INVALID": (422, "The inventory adjustment is invalid."),
    # Import
    "PHARMACY_IMPORT_JOB_NOT_FOUND": (404, "The import job was not found."),
    "PHARMACY_IMPORT_STATE_INVALID": (409, "This action is not allowed in the import job's current state."),
    "PHARMACY_IMPORT_DOCUMENT_NOT_READY": (409, "The uploaded file is not yet available for processing."),
    "PHARMACY_IMPORT_CHECKSUM_MISMATCH": (409, "The file checksum does not match the validated upload."),
    # Public marketplace
    "PHARMACY_MARKETPLACE_LISTING_NOT_AVAILABLE": (404, "This listing is not currently available."),
}


class PharmacyError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> PharmacyError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
