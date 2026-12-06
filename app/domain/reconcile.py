"""Physical inventory reconciliation: compare what should be at a location with what was scanned."""

from __future__ import annotations

from dataclasses import dataclass, field


def normalize_tag(raw: str) -> str:
    """Tags are case-insensitive and scanners often add whitespace; store them upper-case."""
    return "".join(raw.split()).upper()


@dataclass(frozen=True)
class Reconciliation:
    found: list[str] = field(default_factory=list)
    """Expected here and scanned."""
    missing: list[str] = field(default_factory=list)
    """Expected here, not scanned (yet)."""
    misplaced: list[str] = field(default_factory=list)
    """Scanned here, but our records put the asset somewhere else (or it is retired)."""
    unknown: list[str] = field(default_factory=list)
    """Scanned here, but no asset has this tag at all."""

    @property
    def unexpected(self) -> list[str]:
        return sorted(self.misplaced + self.unknown)

    @property
    def progress(self) -> float:
        total = len(self.found) + len(self.missing)
        return 1.0 if total == 0 else len(self.found) / total


def reconcile(expected: set[str], scanned: set[str], known: set[str]) -> Reconciliation:
    """
    expected: tags our records place at the audited location (active statuses only)
    scanned:  tags scanned during the audit
    known:    every tag in the system
    """
    expected = {normalize_tag(t) for t in expected}
    scanned = {normalize_tag(t) for t in scanned}
    known = {normalize_tag(t) for t in known}
    extra = scanned - expected
    return Reconciliation(
        found=sorted(expected & scanned),
        missing=sorted(expected - scanned),
        misplaced=sorted(extra & known),
        unknown=sorted(extra - known),
    )
