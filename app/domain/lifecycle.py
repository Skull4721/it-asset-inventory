"""Asset lifecycle state machine. Pure: no database, no web framework.

    in_stock --> deployed --> in_repair --> deployed ...
        |            |            |
        +------------+-----> retired --> disposed (terminal)

Rules beyond the transition table:
  * ``deployed`` needs a current assignee (that is what check-out does).
  * ``in_stock``, ``retired`` and ``disposed`` need the asset checked in first,
    so assignment history never has a dangling open record.
  * ``disposed`` needs a recorded data-wipe method and a certificate/reference number.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Status(StrEnum):
    IN_STOCK = "in_stock"
    DEPLOYED = "deployed"
    IN_REPAIR = "in_repair"
    RETIRED = "retired"
    DISPOSED = "disposed"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()


class WipeMethod(StrEnum):
    NIST_CLEAR = "nist_800_88_clear"
    NIST_PURGE = "nist_800_88_purge"
    CRYPTO_ERASE = "crypto_erase"
    PHYSICAL_DESTRUCTION = "physical_destruction"
    NO_STORAGE = "no_storage_media"

    @property
    def label(self) -> str:
        return {
            WipeMethod.NIST_CLEAR: "NIST 800-88 Clear (overwrite)",
            WipeMethod.NIST_PURGE: "NIST 800-88 Purge (secure erase)",
            WipeMethod.CRYPTO_ERASE: "Cryptographic erase",
            WipeMethod.PHYSICAL_DESTRUCTION: "Physical destruction (shred/drill)",
            WipeMethod.NO_STORAGE: "No storage media (e.g. monitor)",
        }[self]


TRANSITIONS: dict[Status, frozenset[Status]] = {
    Status.IN_STOCK: frozenset({Status.DEPLOYED, Status.IN_REPAIR, Status.RETIRED}),
    Status.DEPLOYED: frozenset({Status.IN_STOCK, Status.IN_REPAIR}),
    Status.IN_REPAIR: frozenset({Status.DEPLOYED, Status.IN_STOCK, Status.RETIRED}),
    Status.RETIRED: frozenset({Status.DISPOSED, Status.IN_STOCK}),
    Status.DISPOSED: frozenset(),
}

# Statuses where the asset is still "live" inventory (counted, audited, alerted on).
ACTIVE_STATUSES: frozenset[Status] = frozenset({Status.IN_STOCK, Status.DEPLOYED, Status.IN_REPAIR})
# Statuses where an asset may hold an assignee.
ASSIGNABLE_STATUSES: frozenset[Status] = frozenset({Status.DEPLOYED, Status.IN_REPAIR})

MIN_REFERENCE_LENGTH = 3


class TransitionError(ValueError):
    """Raised when a lifecycle change is not allowed. ``errors`` lists every reason."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class TransitionContext:
    has_assignee: bool
    wipe_method: str | None = None
    disposal_reference: str | None = None


def allowed_targets(current: Status) -> frozenset[Status]:
    return TRANSITIONS[current]


def check_transition(current: Status, target: Status, ctx: TransitionContext) -> list[str]:
    """Return every reason the transition is invalid; an empty list means it is allowed."""
    if current == target:
        return [f"Asset is already {target.label.lower()}."]
    if target not in TRANSITIONS[current]:
        allowed = ", ".join(sorted(s.value for s in TRANSITIONS[current])) or "none (terminal)"
        return [f"Cannot move from {current.value} to {target.value}. Allowed: {allowed}."]

    errors: list[str] = []
    if target == Status.DEPLOYED and not ctx.has_assignee:
        errors.append("Deploying requires an assignee. Use check-out.")
    if target not in ASSIGNABLE_STATUSES and ctx.has_assignee:
        errors.append(f"Check the asset in before moving it to {target.value}.")
    if target == Status.DISPOSED:
        errors.extend(_disposal_errors(ctx))
    return errors


def _disposal_errors(ctx: TransitionContext) -> list[str]:
    errors: list[str] = []
    valid_methods = {m.value for m in WipeMethod}
    if not ctx.wipe_method:
        errors.append("Disposal requires a data-wipe method.")
    elif ctx.wipe_method not in valid_methods:
        errors.append(f"Unknown data-wipe method: {ctx.wipe_method!r}.")
    ref = (ctx.disposal_reference or "").strip()
    if len(ref) < MIN_REFERENCE_LENGTH:
        errors.append("Disposal requires a certificate or reference number.")
    return errors


def ensure_transition(current: Status, target: Status, ctx: TransitionContext) -> None:
    errors = check_transition(current, target, ctx)
    if errors:
        raise TransitionError(errors)
