import itertools

import pytest

from app.domain.lifecycle import (
    TRANSITIONS,
    Status,
    TransitionContext,
    TransitionError,
    WipeMethod,
    check_transition,
    ensure_transition,
)

NO_ASSIGNEE = TransitionContext(has_assignee=False)
GOOD_DISPOSAL = TransitionContext(
    has_assignee=False, wipe_method=WipeMethod.NIST_PURGE.value, disposal_reference="CERT-1234"
)


def ctx_for(target: Status) -> TransitionContext:
    """A context that satisfies every side rule for ``target``."""
    if target == Status.DEPLOYED:
        return TransitionContext(has_assignee=True)
    if target == Status.IN_REPAIR:
        return TransitionContext(has_assignee=True)
    if target == Status.DISPOSED:
        return GOOD_DISPOSAL
    return NO_ASSIGNEE


@pytest.mark.parametrize(("current", "target"), [(c, t) for c in Status for t in TRANSITIONS[c]])
def test_every_listed_transition_is_allowed_with_valid_context(current, target):
    assert check_transition(current, target, ctx_for(target)) == []


@pytest.mark.parametrize(
    ("current", "target"),
    [(c, t) for c, t in itertools.product(Status, Status) if t not in TRANSITIONS[c]],
)
def test_every_unlisted_transition_is_rejected(current, target):
    errors = check_transition(current, target, ctx_for(target))
    assert errors, f"{current} -> {target} should be rejected"


def test_documented_happy_path():
    path = [Status.IN_STOCK, Status.DEPLOYED, Status.IN_REPAIR, Status.DEPLOYED]
    for a, b in itertools.pairwise(path):
        ensure_transition(a, b, ctx_for(b))


def test_disposed_is_terminal():
    assert TRANSITIONS[Status.DISPOSED] == frozenset()
    errors = check_transition(Status.DISPOSED, Status.IN_STOCK, NO_ASSIGNEE)
    assert "none (terminal)" in errors[0]


def test_cannot_skip_retirement_before_disposal():
    assert check_transition(Status.IN_STOCK, Status.DISPOSED, GOOD_DISPOSAL)


def test_same_state_is_rejected():
    assert check_transition(Status.IN_STOCK, Status.IN_STOCK, NO_ASSIGNEE) == [
        "Asset is already in stock."
    ]


def test_deploy_requires_assignee():
    errors = check_transition(Status.IN_STOCK, Status.DEPLOYED, NO_ASSIGNEE)
    assert errors == ["Deploying requires an assignee. Use check-out."]


def test_repair_back_to_deployed_requires_assignee():
    assert check_transition(Status.IN_REPAIR, Status.DEPLOYED, NO_ASSIGNEE)
    assert not check_transition(Status.IN_REPAIR, Status.DEPLOYED, TransitionContext(True))


@pytest.mark.parametrize("target", [Status.IN_STOCK, Status.RETIRED])
def test_must_check_in_before_leaving_assignable_states(target):
    errors = check_transition(Status.IN_REPAIR, target, TransitionContext(has_assignee=True))
    assert errors == [f"Check the asset in before moving it to {target.value}."]


def test_in_repair_keeps_assignee():
    assert check_transition(Status.DEPLOYED, Status.IN_REPAIR, TransitionContext(True)) == []


@pytest.mark.parametrize(
    ("wipe", "ref", "expected"),
    [
        (None, "CERT-1", ["Disposal requires a data-wipe method."]),
        ("", "CERT-1", ["Disposal requires a data-wipe method."]),
        ("magnet", "CERT-1", ["Unknown data-wipe method: 'magnet'."]),
        ("nist_800_88_purge", None, ["Disposal requires a certificate or reference number."]),
        ("nist_800_88_purge", "   ", ["Disposal requires a certificate or reference number."]),
        ("nist_800_88_purge", "ab", ["Disposal requires a certificate or reference number."]),
        (
            None,
            None,
            [
                "Disposal requires a data-wipe method.",
                "Disposal requires a certificate or reference number.",
            ],
        ),
    ],
)
def test_disposal_requirements(wipe, ref, expected):
    ctx = TransitionContext(has_assignee=False, wipe_method=wipe, disposal_reference=ref)
    assert check_transition(Status.RETIRED, Status.DISPOSED, ctx) == expected


def test_ensure_transition_raises_with_all_errors():
    with pytest.raises(TransitionError) as info:
        ensure_transition(Status.RETIRED, Status.DISPOSED, NO_ASSIGNEE)
    assert len(info.value.errors) == 2
    assert "data-wipe" in str(info.value)


def test_labels_are_human_readable():
    assert Status.IN_REPAIR.label == "In repair"
    assert all(m.label for m in WipeMethod)
