import pytest

from app.domain.status import (
    TRANSITIONS,
    Actor,
    RegistrationStatus as S,
    TransitionError,
    check_transition,
)

SYSTEM = Actor("system", "worker")
ADMIN = Actor("admin", "uid-1")


def test_every_status_has_transition_rules():
    assert set(TRANSITIONS) == set(S)


def test_happy_path_order():
    path = [
        (S.CUSTOMER_RECEIVED, S.AI_VALIDATION, SYSTEM, False),
        (S.AI_VALIDATION, S.FILES_ORGANIZED, SYSTEM, False),
        (S.FILES_ORGANIZED, S.WAITING_FOR_PAYMENT_CONFIRMATION, SYSTEM, False),
        (S.WAITING_FOR_PAYMENT_CONFIRMATION, S.PAYMENT_CONFIRMED, ADMIN, False),
        (S.PAYMENT_CONFIRMED, S.IRD_AUTOMATION_RUNNING, SYSTEM, True),
        (S.IRD_AUTOMATION_RUNNING, S.WAITING_FOR_HUMAN_REVIEW, SYSTEM, True),
        (S.WAITING_FOR_HUMAN_REVIEW, S.SUBMISSION_AUTHORIZED, ADMIN, True),
        (S.SUBMISSION_AUTHORIZED, S.SUBMITTED, SYSTEM, True),
        (S.SUBMITTED, S.COMPLETED, SYSTEM, True),
    ]
    for current, target, actor, paid in path:
        check_transition(current, target, actor, paid)


def test_system_cannot_confirm_payment():
    with pytest.raises(TransitionError, match="Only an admin"):
        check_transition(S.WAITING_FOR_PAYMENT_CONFIRMATION, S.PAYMENT_CONFIRMED, SYSTEM, False)


def test_system_cannot_authorise_submission():
    with pytest.raises(TransitionError, match="Only an admin"):
        check_transition(S.WAITING_FOR_HUMAN_REVIEW, S.SUBMISSION_AUTHORIZED, SYSTEM, True)


def test_cannot_skip_payment():
    with pytest.raises(TransitionError):
        check_transition(S.FILES_ORGANIZED, S.IRD_AUTOMATION_RUNNING, SYSTEM, False)


def test_failed_retry_into_ird_needs_payment():
    with pytest.raises(TransitionError, match="requires confirmed payment"):
        check_transition(S.FAILED, S.IRD_AUTOMATION_RUNNING, SYSTEM, False)
    check_transition(S.FAILED, S.IRD_AUTOMATION_RUNNING, SYSTEM, True)


def test_completed_is_final():
    for target in S:
        with pytest.raises(TransitionError):
            check_transition(S.COMPLETED, target, ADMIN, True)
