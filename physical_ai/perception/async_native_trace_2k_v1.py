"""Opt-in bounded completion telemetry for native 2K perception."""

from .async_native_2k_v1 import AsyncNativePerception
from .native_mailbox import CompletionTrace


class TracedNativePerception(CompletionTrace, AsyncNativePerception):
    """Keep the 2K profile's admission rules and record completion decisions."""
