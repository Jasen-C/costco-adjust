"""Tier-2 experimental local warehouse inventory adapter placeholder."""

from __future__ import annotations

from datetime import date

from app.sources.base import SourceResult


class WarehouseProbeSource:
    """Placeholder for optional local warehouse stock/price lookup.

    Costco does not publish an official public warehouse inventory API, and
    undocumented app endpoints change frequently / use bot protection. Keeping
    this isolated behind PriceSource ensures Tier-1 coupon/savings matching
    never breaks when warehouse endpoints change.
    """

    name = "warehouse_probe"
    display_name = "Local Warehouse Inventory Check (Experimental)"

    def __init__(self, warehouse_codes: list[str]) -> None:
        self.warehouse_codes = warehouse_codes

    def fetch(self, today: date) -> SourceResult:
        codes = ", ".join(f"#{c}" for c in self.warehouse_codes) if self.warehouse_codes else "none"
        return SourceResult(
            source_name=self.name,
            status="experimental",
            message=(
                f"Configured for warehouse(s): {codes}. Direct Costco app API connector "
                "is planned for Phase 3; use one-tap Copy Item # on eligible or receipt items "
                "to verify live warehouse price in the Costco app."
            ),
        )
