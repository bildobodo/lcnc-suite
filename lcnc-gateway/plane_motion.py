"""Stable commanded poses, with a separate bounded feedback check.

LinuxCNC 2.9.4 keeps the enabled planner's command separate from feedback,
also after G38 stops the planner. Never use encoder noise as a revision.
"""
from typing import Any

from gateway_util import TWP_POSE_EPS_DEG
from plane_points import finite_vector

# Admission, not metrological accuracy: allow five 0.002 mm encoder steps
# at rest. This is stricter than surface_map.PLACE_TOL_MM (0.05 mm).
# Contact coordinates themselves remain the latched #506x feedback.
LINEAR_FOLLOW_TOL_MM = 0.01
# LinuxCNC 2.9.4 save_parameters writes %f: half of its 1e-6 quantum,
# plus 1e-9 for binary arithmetic and the routine's decimal arguments.
# Only file-to-live comparisons use this bound, never two live bases.
PARAMETER_FILE_TOL = 0.000000501


class FeedbackNotSettled(ValueError):
    """Finite feedback outside its bound; other invalid state is not retryable."""


def commanded_joints(st: Any, *, feedback_indices: tuple[int, ...] = (0, 1, 2, 3, 4, 5)) -> tuple[float, ...]:
    command = finite_vector(tuple(getattr(st, 'joint_position', ()) or ())[:6], 6)
    actual = finite_vector(tuple(getattr(st, 'joint_actual_position', ()) or ())[:6], 6)
    if any(abs(actual[i]-command[i]) > (LINEAR_FOLLOW_TOL_MM if i < 3 else TWP_POSE_EPS_DEG)
           for i in feedback_indices):
        raise FeedbackNotSettled('Position feedback differs from command — check standstill')
    return command


def commanded_xyz(st: Any) -> tuple[float, ...]:
    command = finite_vector(tuple(getattr(st, 'position', ()) or ())[:3], 3)
    actual = finite_vector(tuple(getattr(st, 'actual_position', ()) or ())[:3], 3)
    if max(abs(a-c) for a, c in zip(actual, command)) > LINEAR_FOLLOW_TOL_MM:
        raise FeedbackNotSettled('Position feedback differs from command — check standstill')
    return command
