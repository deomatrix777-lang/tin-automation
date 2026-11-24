"""Registration status lifecycle.

Every status change goes through `check_transition`. It enforces three rules:

1. Only the transitions listed in TRANSITIONS are allowed.
2. Payment and final IRD submission can only be confirmed by an admin.
3. No IRD work can start or continue unless payment was confirmed.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class RegistrationStatus(StrEnum):
    CUSTOMER_RECEIVED = "CUSTOMER_RECEIVED"
    AI_VALIDATION = "AI_VALIDATION"
    FILES_ORGANIZED = "FILES_ORGANIZED"
    WAITING_FOR_PAYMENT_CONFIRMATION = "WAITING_FOR_PAYMENT_CONFIRMATION"
    PAYMENT_CONFIRMED = "PAYMENT_CONFIRMED"
    IRD_AUTOMATION_RUNNING = "IRD_AUTOMATION_RUNNING"
    WAITING_FOR_HUMAN_REVIEW = "WAITING_FOR_HUMAN_REVIEW"
    SUBMISSION_AUTHORIZED = "SUBMISSION_AUTHORIZED"
    SUBMITTED = "SUBMITTED"
    COMPLETED = "COMPLETED"
    NEEDS_CORRECTION = "NEEDS_CORRECTION"
    FAILED = "FAILED"


S = RegistrationStatus

TRANSITIONS: dict[RegistrationStatus, frozenset[RegistrationStatus]] = {
    S.CUSTOMER_RECEIVED: frozenset({S.AI_VALIDATION, S.NEEDS_CORRECTION, S.FAILED}),
    S.AI_VALIDATION: frozenset({S.FILES_ORGANIZED, S.NEEDS_CORRECTION, S.FAILED}),
    S.NEEDS_CORRECTION: frozenset({S.AI_VALIDATION, S.FAILED}),
    S.FILES_ORGANIZED: frozenset({S.WAITING_FOR_PAYMENT_CONFIRMATION, S.FAILED}),
    S.WAITING_FOR_PAYMENT_CONFIRMATION: frozenset({S.PAYMENT_CONFIRMED, S.NEEDS_CORRECTION}),
    S.PAYMENT_CONFIRMED: frozenset({S.IRD_AUTOMATION_RUNNING, S.FAILED}),
    S.IRD_AUTOMATION_RUNNING: frozenset({S.WAITING_FOR_HUMAN_REVIEW, S.FAILED}),
    # IRD_AUTOMATION_RUNNING again: staff closed the browser before submitting and prepare it again.
    S.WAITING_FOR_HUMAN_REVIEW: frozenset({S.SUBMISSION_AUTHORIZED, S.IRD_AUTOMATION_RUNNING, S.NEEDS_CORRECTION, S.FAILED}),
    S.SUBMISSION_AUTHORIZED: frozenset({S.SUBMITTED, S.FAILED}),
    S.SUBMITTED: frozenset({S.COMPLETED, S.FAILED}),
    S.COMPLETED: frozenset(),
    # Recovery after an error: re-check documents, ask the customer, or retry IRD.
    S.FAILED: frozenset({S.AI_VALIDATION, S.NEEDS_CORRECTION, S.IRD_AUTOMATION_RUNNING}),
}

# Only an authenticated admin may move a registration into these statuses.
ADMIN_ONLY: frozenset[RegistrationStatus] = frozenset({S.PAYMENT_CONFIRMED, S.SUBMISSION_AUTHORIZED})

# These statuses are reachable only after an admin has confirmed payment.
REQUIRES_PAYMENT: frozenset[RegistrationStatus] = frozenset(
    {
        S.IRD_AUTOMATION_RUNNING,
        S.WAITING_FOR_HUMAN_REVIEW,
        S.SUBMISSION_AUTHORIZED,
        S.SUBMITTED,
        S.COMPLETED,
    }
)


@dataclass(frozen=True)
class Actor:
    kind: Literal["system", "admin"]
    id: str


class TransitionError(Exception):
    """The requested status change is not allowed."""


def check_transition(
    current: RegistrationStatus,
    target: RegistrationStatus,
    actor: Actor,
    payment_confirmed: bool,
) -> None:
    if target not in TRANSITIONS[current]:
        raise TransitionError(f"Cannot move from {current} to {target}")
    if target in ADMIN_ONLY and actor.kind != "admin":
        raise TransitionError(f"Only an admin can set {target}")
    if target in REQUIRES_PAYMENT and not payment_confirmed:
        raise TransitionError(f"{target} requires confirmed payment")


# Wording customers see when they send STATUS on WhatsApp.
CUSTOMER_STATUS_TEXT: dict[RegistrationStatus, str] = {
    S.CUSTOMER_RECEIVED: "We have received your details and documents.",
    S.AI_VALIDATION: "We are checking your documents.",
    S.FILES_ORGANIZED: "Your documents have been checked.",
    S.WAITING_FOR_PAYMENT_CONFIRMATION: "We are waiting to confirm your payment.",
    S.PAYMENT_CONFIRMED: "Your payment is confirmed. We will start your IRD application soon.",
    S.IRD_AUTOMATION_RUNNING: "We are preparing your IRD application.",
    S.WAITING_FOR_HUMAN_REVIEW: "Our team is reviewing your IRD application.",
    S.SUBMISSION_AUTHORIZED: "Your IRD application is approved for submission.",
    S.SUBMITTED: "Your application has been submitted to the IRD.",
    S.COMPLETED: "Your TIN registration is complete.",
    S.NEEDS_CORRECTION: "We need some corrections from you. Please answer our last message, or our team will contact you.",
    S.FAILED: "There is a delay with your application. Our team is looking into it.",
}
