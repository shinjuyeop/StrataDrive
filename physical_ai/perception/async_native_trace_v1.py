"""Opt-in bounded completion telemetry for native 4K perception."""

from .async_native_v1 import AsyncNativePerception
from .native_mailbox import CompletionTrace


class TracedNativePerception(CompletionTrace, AsyncNativePerception):
    """Keep the 4K profile's admission rules and record completion decisions."""
