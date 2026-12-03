"""Domain-specific adapter exports delegating to Shared Core engines."""

from taqamind.domains.iron_manufacturing.adapters.unit_mapper import (
    UnitAwareColumnMapperAdapter,
)

__all__ = ["UnitAwareColumnMapperAdapter"]
