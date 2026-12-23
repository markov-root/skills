"""One finding type shared by artifact validation and consumer joins."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    """One reported finding. `condition` is the blocking condition or advisory
    check that produced it; `severity` is 'blocking' for the four ADR 0004
    conditions and otherwise 'high' | 'medium' | 'low'. The message ALWAYS
    names what would make it pass — a finding a reader cannot act on is a
    defect in this command (criterion 8), so every message carries a
    'to pass:' clause. The test suite enforces that marker."""

    condition: str
    severity: str  # "blocking" | "high" | "medium" | "low"
    location: str  # project-root-relative path or slug-scoped anchor
    message: str

    def to_dict(self) -> dict:
        return {
            "condition": self.condition,
            "severity": self.severity,
            "location": self.location,
            "message": self.message,
        }
