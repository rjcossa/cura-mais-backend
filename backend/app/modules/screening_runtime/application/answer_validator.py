"""Answer validation against the immutable published definition (spec
section 10.4). Each question type has its own structural/range checks,
driven by the question's `answer_configuration` (spec 4.5 / Agent 1 spec
15.4's `answer_configuration JSONB`) — hard bounds (`hardMin`/`hardMax` or
type-specific equivalents) reject the write outright, soft bounds
(`warningMin`/`warningMax`) accept the answer but return a
`VALUE_OUTSIDE_EXPECTED_RANGE` warning (spec 10.4's own example).

`FILE_UPLOAD`/`IMAGE_UPLOAD` questions are deliberately not handled here —
their "answer" is a file reference maintained by `file_service.py` once
Documents confirms the upload is `AVAILABLE` (see that module's docstring
for why), never a value a client submits through the general answer-save
endpoints.
"""

from __future__ import annotations

import datetime

from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.shared.screening_definitions.port import PublishedQuestion

WARNING_OUT_OF_RANGE = "VALUE_OUTSIDE_EXPECTED_RANGE"


class AnswerValidationResult:
    __slots__ = ("value", "warnings")

    def __init__(self, value, warnings: list[dict]) -> None:
        self.value = value
        self.warnings = warnings


def _invalid(message: str) -> ScreeningRuntimeError:
    return ScreeningRuntimeError.for_code("SCREENING_ANSWER_INVALID", message)


def _check_numeric_range(
    value: float,
    config: dict,
    *,
    hard_min_key="hardMin",
    hard_max_key="hardMax",
    warning_min_key="warningMin",
    warning_max_key="warningMax",
) -> list[dict]:
    hard_min = config.get(hard_min_key)
    hard_max = config.get(hard_max_key)
    if hard_min is not None and value < hard_min:
        raise _invalid(f"Value must be at least {hard_min}.")
    if hard_max is not None and value > hard_max:
        raise _invalid(f"Value must be at most {hard_max}.")

    warning_min = config.get(warning_min_key)
    warning_max = config.get(warning_max_key)
    if (warning_min is not None and value < warning_min) or (warning_max is not None and value > warning_max):
        return [{"code": WARNING_OUT_OF_RANGE, "message": "Please confirm the value entered."}]
    return []


def _validate_choice(value, question: PublishedQuestion) -> tuple[object, list[dict]]:
    if not isinstance(value, str):
        raise _invalid("A single-choice answer must be an option code.")
    valid_codes = {o.value_code for o in question.options if o.active}
    if value not in valid_codes:
        raise _invalid(f"'{value}' is not a valid option for this question.")
    return value, []


def _validate_multiple_choice(value, question: PublishedQuestion) -> tuple[object, list[dict]]:
    if not isinstance(value, list) or not value:
        raise _invalid("A multiple-choice answer must be a non-empty list of option codes.")
    valid_codes = {o.value_code for o in question.options if o.active}
    seen: list[str] = []
    for code in value:
        if not isinstance(code, str) or code not in valid_codes:
            raise _invalid(f"'{code}' is not a valid option for this question.")
        if code not in seen:
            seen.append(code)
    max_selections = question.answer_configuration.get("maxSelections")
    if max_selections is not None and len(seen) > max_selections:
        raise _invalid(f"At most {max_selections} option(s) may be selected.")
    return seen, []


def _validate_text(value, question: PublishedQuestion, *, default_max: int) -> tuple[object, list[dict]]:
    if not isinstance(value, str) or not value.strip():
        raise _invalid("A text answer is required.")
    max_length = question.answer_configuration.get("maxLength", default_max)
    if len(value) > max_length:
        raise _invalid(f"Text must be at most {max_length} characters.")
    return value, []


def _validate_number(value, question: PublishedQuestion, *, integer: bool) -> tuple[object, list[dict]]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _invalid("A numeric answer is required.")
    if integer and not float(value).is_integer():
        raise _invalid("A whole number is required.")
    warnings = _check_numeric_range(float(value), question.answer_configuration)
    return (int(value) if integer else float(value)), warnings


def _parse_temporal(value, kind: str):
    if not isinstance(value, str):
        raise _invalid(f"A valid {kind} string is required.")
    try:
        if kind == "date":
            return datetime.date.fromisoformat(value)
        if kind == "time":
            return datetime.time.fromisoformat(value)
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _invalid(f"'{value}' is not a valid {kind}.") from exc


def _validate_measurement(value, question: PublishedQuestion) -> tuple[object, list[dict]]:
    if not isinstance(value, dict) or "value" not in value or "unit" not in value:
        raise _invalid("A measurement answer requires 'value' and 'unit'.")
    raw_value = value["value"]
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise _invalid("Measurement value must be numeric.")
    unit = value["unit"]
    allowed_units = question.answer_configuration.get("allowedUnits")
    if allowed_units and unit not in allowed_units:
        raise _invalid(f"'{unit}' is not a supported unit for this question.")
    warnings = _check_numeric_range(float(raw_value), question.answer_configuration)
    return {"value": float(raw_value), "unit": unit}, warnings


def _validate_blood_pressure(value, question: PublishedQuestion) -> tuple[object, list[dict]]:
    if not isinstance(value, dict) or "systolic" not in value or "diastolic" not in value:
        raise _invalid("A blood pressure answer requires 'systolic' and 'diastolic'.")
    systolic, diastolic = value["systolic"], value["diastolic"]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (systolic, diastolic)):
        raise _invalid("Systolic and diastolic values must be numeric.")
    if systolic <= diastolic:
        raise _invalid("Systolic pressure must be greater than diastolic pressure.")

    config = question.answer_configuration
    hard_systolic = config.get("hardSystolicRange", [40, 300])
    hard_diastolic = config.get("hardDiastolicRange", [20, 200])
    if not (hard_systolic[0] <= systolic <= hard_systolic[1]):
        raise _invalid(f"Systolic pressure must be between {hard_systolic[0]} and {hard_systolic[1]}.")
    if not (hard_diastolic[0] <= diastolic <= hard_diastolic[1]):
        raise _invalid(f"Diastolic pressure must be between {hard_diastolic[0]} and {hard_diastolic[1]}.")

    warnings = []
    warning_systolic = config.get("warningSystolicRange")
    warning_diastolic = config.get("warningDiastolicRange")
    if (warning_systolic and not (warning_systolic[0] <= systolic <= warning_systolic[1])) or (
        warning_diastolic and not (warning_diastolic[0] <= diastolic <= warning_diastolic[1])
    ):
        warnings.append({"code": WARNING_OUT_OF_RANGE, "message": "Please confirm the blood pressure entered."})

    return {"systolic": int(systolic), "diastolic": int(diastolic), "unit": value.get("unit", "MMHG")}, warnings


def _validate_list_of_entries(value, question: PublishedQuestion) -> tuple[object, list[dict]]:
    if not isinstance(value, list):
        raise _invalid("A list answer is required.")
    max_items = question.answer_configuration.get("maxItems", 50)
    if len(value) > max_items:
        raise _invalid(f"At most {max_items} entries are allowed.")
    for entry in value:
        if not isinstance(entry, dict) or not str(entry.get("name", "")).strip():
            raise _invalid("Each entry requires a 'name'.")
    return value, []


_TEMPORAL_TYPES = {"DATE": "date", "TIME": "time", "DATETIME": "datetime"}
_MEASUREMENT_TYPES = {"HEIGHT", "WEIGHT", "TEMPERATURE", "HEART_RATE", "OXYGEN_SATURATION"}
_LIST_TYPES = {"MEDICATION_LIST", "CONDITION_LIST", "ALLERGY_LIST"}


def validate_answer(question: PublishedQuestion, raw_value) -> AnswerValidationResult:
    question_type = question.question_type

    if question_type == "YES_NO":
        if not isinstance(raw_value, bool):
            raise _invalid("A yes/no answer must be true or false.")
        return AnswerValidationResult(raw_value, [])

    if question_type == "SINGLE_CHOICE":
        value, warnings = _validate_choice(raw_value, question)
        return AnswerValidationResult(value, warnings)

    if question_type == "MULTIPLE_CHOICE":
        value, warnings = _validate_multiple_choice(raw_value, question)
        return AnswerValidationResult(value, warnings)

    if question_type == "SHORT_TEXT":
        value, warnings = _validate_text(raw_value, question, default_max=255)
        return AnswerValidationResult(value, warnings)

    if question_type == "LONG_TEXT":
        value, warnings = _validate_text(raw_value, question, default_max=5000)
        return AnswerValidationResult(value, warnings)

    if question_type == "INTEGER":
        value, warnings = _validate_number(raw_value, question, integer=True)
        return AnswerValidationResult(value, warnings)

    if question_type == "DECIMAL":
        value, warnings = _validate_number(raw_value, question, integer=False)
        return AnswerValidationResult(value, warnings)

    if question_type == "SCALE":
        value, warnings = _validate_number(raw_value, question, integer=True)
        config = question.answer_configuration
        min_value, max_value = config.get("minValue", 1), config.get("maxValue", 10)
        if not (min_value <= value <= max_value):
            raise _invalid(f"Scale value must be between {min_value} and {max_value}.")
        return AnswerValidationResult(value, warnings)

    if question_type in _TEMPORAL_TYPES:
        kind = _TEMPORAL_TYPES[question_type]
        parsed = _parse_temporal(raw_value, kind)
        config = question.answer_configuration
        min_bound, max_bound = config.get(f"min{kind.capitalize()}"), config.get(f"max{kind.capitalize()}")
        if min_bound is not None and str(parsed) < min_bound:
            raise _invalid(f"Value must not be before {min_bound}.")
        if max_bound is not None and str(parsed) > max_bound:
            raise _invalid(f"Value must not be after {max_bound}.")
        return AnswerValidationResult(raw_value, [])

    if question_type in _MEASUREMENT_TYPES:
        value, warnings = _validate_measurement(raw_value, question)
        return AnswerValidationResult(value, warnings)

    if question_type == "BLOOD_PRESSURE":
        value, warnings = _validate_blood_pressure(raw_value, question)
        return AnswerValidationResult(value, warnings)

    if question_type in _LIST_TYPES:
        value, warnings = _validate_list_of_entries(raw_value, question)
        return AnswerValidationResult(value, warnings)

    raise _invalid(f"Unsupported question type: {question_type}")
