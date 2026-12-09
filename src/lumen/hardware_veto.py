"""Simulated fail-closed hardware veto latch."""

from __future__ import annotations

from enum import Enum
from typing import Any, Callable, Dict, List, Optional


class LatchState(str, Enum):
    ARMED = "ARMED"
    TRIGGERED = "TRIGGERED"
    DISABLED = "DISABLED"


class HardwareVeto:
    """Binary latch for externalized safety enforcement.

    Risk assessment may be probabilistic upstream. The boundary is binary:
    at or above threshold, the latch triggers and remains triggered until reset.
    """

    def __init__(self, threshold: float = 0.75,
                 authorizer: Optional[Callable[[str, Any], bool]] = None,
                 record: Any = None):
        """``authorizer(action, authorization)`` decides disable/reset (CE-7).

        With no authorizer the latch cannot be disabled or reset at all
        (fail-closed). ``record`` is an optional Chronicle that receives
        VETO_TRIGGERED / VETO_DISABLED / VETO_RESET events.
        """
        if not 0.0 < threshold <= 1.0:
            raise ValueError(f"threshold must be in (0.0, 1.0], got {threshold}")
        self.threshold = threshold
        self.state = LatchState.ARMED
        self._trigger_reason: Optional[str] = None
        self._authorizer = authorizer
        self._record = record
        self._history: List[Dict[str, Any]] = []

    def _log(self, event_type: str, data: Dict[str, Any]) -> None:
        self._history.append({"event": event_type, **data})
        if self._record is not None:
            self._record.append(event_type, data)

    def _authorize(self, action: str, authorization: Any) -> None:
        try:
            allowed = self._authorizer is not None and self._authorizer(action, authorization) is True
        except Exception:
            allowed = False
        if not allowed:
            raise PermissionError(f"veto {action} refused: not authorized")

    def evaluate(self, risk_score: float, reason: str = "") -> LatchState:
        if not 0.0 <= risk_score <= 1.0:
            raise ValueError(f"risk_score must be in [0.0, 1.0], got {risk_score}")
        if self.state != LatchState.ARMED:
            return self.state
        if risk_score >= self.threshold:
            self.state = LatchState.TRIGGERED
            self._trigger_reason = reason or f"risk_score={risk_score:.4f} >= threshold={self.threshold:.4f}"
            self._log("VETO_TRIGGERED", {"reason": self._trigger_reason, "risk_score": risk_score})
        return self.state

    def disable(self, authorization: Any = None) -> LatchState:
        self._authorize("disable", authorization)
        self._log("VETO_DISABLED", {"prior_state": self.state.value, "reason": self._trigger_reason})
        self.state = LatchState.DISABLED
        return self.state

    def reset(self, authorization: Any = None) -> LatchState:
        self._authorize("reset", authorization)
        self._log("VETO_RESET", {"prior_state": self.state.value, "reason": self._trigger_reason})
        self.state = LatchState.ARMED
        self._trigger_reason = None
        return self.state

    @property
    def trigger_history(self) -> List[Dict[str, Any]]:
        """Every trigger, disable and reset, oldest first; reset keeps it."""
        return [dict(item) for item in self._history if item["event"] == "VETO_TRIGGERED"]

    @property
    def trigger_reason(self) -> Optional[str]:
        return self._trigger_reason

    @property
    def is_halted(self) -> bool:
        return self.state == LatchState.TRIGGERED
