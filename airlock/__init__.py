"""Airlock - content firewall for AI agents."""

from .engine import Guard, ScanResult, VERSION, inspect, default_guard  # noqa: F401
from . import forensics  # noqa: F401

__version__ = VERSION
