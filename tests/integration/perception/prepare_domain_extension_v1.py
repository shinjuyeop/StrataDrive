"""Reconstruct the occlusion extension with its own plan validation."""

from prepare_domain_v1 import _prepare, preflight_gate as preflight_gate
from domain_extension_v1 import validate_plan


def prepare(capture, plan_path, freeze_path, exclusion_path, output):
    return _prepare(capture, plan_path, freeze_path, exclusion_path, output, validator=validate_plan)
