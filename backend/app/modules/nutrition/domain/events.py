"""Domain events published by the Nutrition module (spec section 20.1).

Same transactional-outbox pattern as every other module: written to this
module's own `nutrition_event_outbox` table in the same transaction as the
business change, delivered by `app.core.outbox.OutboxDispatcher` outside
any request transaction. See `application/outbox_dispatcher.py`.

The full spec 20.1 vocabulary is listed here up front even though only
engagement/assessment/goal/measurement events are actually enqueued by the
services built so far — plan/recipe/assignment/log/adherence/progress/
safety/referral events will be enqueued once those iterations are built
(see NUTRITION_MODULE_HANDOFF.md).
"""

from __future__ import annotations


class NutritionEvent:
    ENGAGEMENT_CREATED = "NutritionEngagementCreated"
    ENGAGEMENT_ACTIVATED = "NutritionEngagementActivated"
    ENGAGEMENT_PAUSED = "NutritionEngagementPaused"
    ENGAGEMENT_RESUMED = "NutritionEngagementResumed"
    ENGAGEMENT_COMPLETED = "NutritionEngagementCompleted"
    ENGAGEMENT_TERMINATED = "NutritionEngagementTerminated"
    CARE_TEAM_MEMBER_ADDED = "NutritionCareTeamMemberAdded"
    CARE_TEAM_MEMBER_REMOVED = "NutritionCareTeamMemberRemoved"

    ASSESSMENT_CREATED = "NutritionAssessmentCreated"
    ASSESSMENT_COMPLETED = "NutritionAssessmentCompleted"
    ASSESSMENT_SUPERSEDED = "NutritionAssessmentSuperseded"
    ASSESSMENT_SAFETY_CONCERN_DETECTED = "NutritionAssessmentSafetyConcernDetected"

    GOAL_CREATED = "NutritionGoalCreated"
    GOAL_ACTIVATED = "NutritionGoalActivated"
    GOAL_CHANGED = "NutritionGoalChanged"
    GOAL_ACHIEVED = "NutritionGoalAchieved"
    GOAL_PAUSED = "NutritionGoalPaused"
    GOAL_SUPERSEDED = "NutritionGoalSuperseded"

    MEASUREMENT_RECORDED = "NutritionMeasurementRecorded"
    MEASUREMENT_CORRECTED = "NutritionMeasurementCorrected"
    MEASUREMENT_VERIFIED = "NutritionMeasurementVerified"
    MEASUREMENT_SAFETY_THRESHOLD_CROSSED = "NutritionMeasurementSafetyThresholdCrossed"

    CALCULATION_COMPLETED = "NutritionCalculationCompleted"
    CALCULATION_REVIEWED = "NutritionCalculationReviewed"
    CALCULATION_OVERRIDDEN = "NutritionCalculationOverridden"

    PLAN_CREATED = "NutritionPlanCreated"
    PLAN_DRAFT_VERSION_CREATED = "NutritionPlanDraftVersionCreated"
    PLAN_VALIDATION_COMPLETED = "NutritionPlanValidationCompleted"
    PLAN_REVIEW_REQUESTED = "NutritionPlanReviewRequested"
    PLAN_VERSION_PUBLISHED = "NutritionPlanVersionPublished"
    PLAN_VERSION_WITHDRAWN = "NutritionPlanVersionWithdrawn"
    PLAN_ASSIGNMENT_CREATED = "NutritionPlanAssignmentCreated"
    PLAN_ASSIGNMENT_ACTIVATED = "NutritionPlanAssignmentActivated"
    PLAN_ACKNOWLEDGED = "NutritionPlanAcknowledged"
    PLAN_ASSIGNMENT_PAUSED = "NutritionPlanAssignmentPaused"
    PLAN_ASSIGNMENT_REPLACED = "NutritionPlanAssignmentReplaced"
    PLAN_ASSIGNMENT_REVOKED = "NutritionPlanAssignmentRevoked"
    PLAN_ASSIGNMENT_EXPIRED = "NutritionPlanAssignmentExpired"

    RECIPE_CREATED = "NutritionRecipeCreated"
    RECIPE_DRAFTED = "NutritionRecipeDrafted"
    RECIPE_SUBMITTED_FOR_MODERATION = "NutritionRecipeSubmittedForModeration"
    RECIPE_MODERATION_REJECTED = "NutritionRecipeModerationRejected"
    RECIPE_VERSION_PUBLISHED = "NutritionRecipeVersionPublished"
    RECIPE_ARCHIVED = "NutritionRecipeArchived"
    RECIPE_RETIRED = "NutritionRecipeRetired"

    SHOPPING_LIST_GENERATION_REQUESTED = "NutritionShoppingListGenerationRequested"
    SHOPPING_LIST_READY = "NutritionShoppingListReady"
    SHOPPING_LIST_GENERATION_FAILED = "NutritionShoppingListGenerationFailed"

    MEAL_LOG_SUBMITTED = "NutritionMealLogSubmitted"
    MEAL_LOG_CORRECTED = "NutritionMealLogCorrected"
    ADHERENCE_RECORDED = "NutritionAdherenceRecorded"
    ADHERENCE_SUMMARY_UPDATED = "NutritionAdherenceSummaryUpdated"

    PROGRESS_REVIEW_FINALISED = "NutritionProgressReviewFinalised"
    PROGRESS_REVIEW_AMENDED = "NutritionProgressReviewAmended"
    FOLLOW_UP_RECOMMENDED = "NutritionFollowUpRecommended"

    SAFETY_FLAG_RAISED = "NutritionSafetyFlagRaised"
    SAFETY_FLAG_ACKNOWLEDGED = "NutritionSafetyFlagAcknowledged"
    SAFETY_FLAG_ESCALATED = "NutritionSafetyFlagEscalated"
    SAFETY_FLAG_RESOLVED = "NutritionSafetyFlagResolved"
    REFERRAL_ISSUED = "NutritionReferralIssued"
    REFERRAL_STATUS_CHANGED = "NutritionReferralStatusChanged"
