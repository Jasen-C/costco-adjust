"""Base protocol and result types for pluggable PriceSource adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from app.models import DealCreateRequest


@dataclass
class SourceResult:
    source_name: str
    status: str  # ok | degraded | disabled | experimental
    message: str
    deals: list[DealCreateRequest] = field(default_factory=list)


class PriceSource(Protocol):
    name: str
    display_name: str

    def fetch(self, today: date) -> SourceResult:
        ...
