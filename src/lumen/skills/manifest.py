"""Skill manifest schema.

Skill manifests describe capability candidates. A manifest is not runtime
authority. Promotion requires tests, evaluation, receipt, and review.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass(frozen=True)
class SkillIO:
    name: str
    schema: Dict[str, Any]
    description: str = ""


@dataclass(frozen=True)
class SkillEvaluation:
    command: str
    success_criteria: str
    required: bool = True


@dataclass(frozen=True)
class SkillManifest:
    name: str
    version: str
    description: str
    inputs: List[SkillIO]
    outputs: List[SkillIO]
    required_providers: List[str] = field(default_factory=list)
    evaluations: List[SkillEvaluation] = field(default_factory=list)
    evidence_level: str = "E0"
    signature: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    def manifest_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    # Levels above the project's standing (E2) must be backed by evidence,
    # not asserted by the manifest's author (CE-8).
    SELF_ASSERTABLE_LEVELS = frozenset({"E0", "E1", "E2"})

    def unsigned_hash(self) -> str:
        body = self.to_dict()
        body["signature"] = None
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def validate_for_candidate(self, signature_verifier: Optional[Callable[[str, str], bool]] = None) -> None:
        if not self.name.strip():
            raise ValueError("skill name is required")
        if not self.version.strip():
            raise ValueError("skill version is required")
        if self.evidence_level not in {"E0", "E1", "E2", "E3", "E4", "E5"}:
            raise ValueError(f"invalid evidence_level: {self.evidence_level}")
        if self.evidence_level not in self.SELF_ASSERTABLE_LEVELS:
            if not self.signature or signature_verifier is None:
                raise ValueError(f"evidence_level {self.evidence_level} needs a verified signature")
            try:
                ok = signature_verifier(self.unsigned_hash(), self.signature) is True
            except Exception:
                ok = False
            if not ok:
                raise ValueError(f"evidence_level {self.evidence_level} signature did not verify")
