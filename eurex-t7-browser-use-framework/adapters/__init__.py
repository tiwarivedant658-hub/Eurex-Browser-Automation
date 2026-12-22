"""Modular platform adapters registered independently from the core execution engine."""

from adapters.base_adapter import BasePlatformAdapter
from adapters.ecommerce import EcommerceAdapter
from adapters.eurex_t7 import EurexT7Adapter
from models.intent import PlatformType


class AdapterRegistry:
    """Extensible registry mapping platforms to concrete adapters."""

    def __init__(self) -> None:
        self._adapters: dict[PlatformType, BasePlatformAdapter] = {}

    def register(self, adapter: BasePlatformAdapter) -> None:
        self._adapters[adapter.platform_type] = adapter

    def get(self, platform: PlatformType) -> BasePlatformAdapter | None:
        return self._adapters.get(platform)

    def detect(self, query: str, url: str | None = None) -> BasePlatformAdapter | None:
        best: tuple[float, BasePlatformAdapter] | None = None
        for adapter in self._adapters.values():
            score = adapter.detect_platform(query, url)
            if score > 0 and (best is None or score > best[0]):
                best = (score, adapter)
        return best[1] if best else None

    def list_platforms(self) -> list[str]:
        return [p.value for p in self._adapters]


def create_default_registry() -> AdapterRegistry:
    registry = AdapterRegistry()
    registry.register(EurexT7Adapter())
    registry.register(EcommerceAdapter())
    return registry


__all__ = ["AdapterRegistry", "BasePlatformAdapter", "EcommerceAdapter", "EurexT7Adapter", "create_default_registry"]
