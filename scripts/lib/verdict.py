"""The conclusion of a measurement. Computed here from numbers; nothing else can set it."""
from __future__ import annotations

from typing import Dict, List

from .pixels import CHANGED_PIXEL_RATIO_MAXIMUM, FIDELITY_MINIMUM

RESTORED = "RESTORED"
RESTORED_WITH_GAPS = "RESTORED_WITH_GAPS"
NOT_RESTORED = "NOT_RESTORED"


def conclude(valid: bool, problems: List[str], visual: Dict[str, float], unmeasured: List[str],
             extra_failures: List[str] | None = None, *, fluid_host_waived: bool = False) -> Dict[str, object]:
    """RESTORED only when the measurement is valid, both numbers meet the bar, extra checks pass, and nothing went unmeasured."""
    reasons: List[str] = []
    if not valid:
        reasons.extend(f"measurement invalid: {p}" for p in problems)
        return {"conclusion": NOT_RESTORED, "reasons": reasons}
    if not fluid_host_waived:
        fidelity, changed = visual["fidelity"], visual["changedPixelRatio"]
        if fidelity < FIDELITY_MINIMUM:
            reasons.append(f"fidelity {fidelity:.3f} < {FIDELITY_MINIMUM}")
        if changed > CHANGED_PIXEL_RATIO_MAXIMUM:
            reasons.append(f"changed pixels {changed:.3f} > {CHANGED_PIXEL_RATIO_MAXIMUM}")
    if extra_failures:
        reasons.extend(extra_failures)
    if reasons:
        return {"conclusion": NOT_RESTORED, "reasons": reasons}
    if unmeasured or fluid_host_waived:
        return {"conclusion": RESTORED_WITH_GAPS, "reasons": [f"not measured: {u}" for u in unmeasured]}
    return {"conclusion": RESTORED, "reasons": []}
