"""Auto-discovery and registration of feature subgraphs."""

import importlib
import pkgutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from langgraph.graph import END, StateGraph
from pydantic import BaseModel, ConfigDict

from hr_ai.application.graph.state import GraphState
from hr_ai.application.runtime import RuntimeServices


class FeatureManifest(BaseModel):
    """Public metadata required for a feature plugin."""

    model_config = ConfigDict(frozen=True)

    name: str
    intent: str
    description: str
    enabled_by_default: bool = False


FeatureHandler = Callable[[GraphState], dict[str, Any]]


class FeatureRegistry:
    """Discover feature packages and compile each feature as a subgraph."""

    def __init__(self) -> None:
        self._features: dict[str, tuple[FeatureManifest, Any]] = {}

    def discover(
        self, package_path: list[str], package_name: str, container: RuntimeServices
    ) -> None:
        """Import each plugin package, read its manifest, and build its graph."""
        for module in pkgutil.iter_modules(package_path):
            manifest_module = importlib.import_module(f"{package_name}.{module.name}.manifest")
            feature_graph = importlib.import_module(f"{package_name}.{module.name}.graph")
            manifest: FeatureManifest = manifest_module.MANIFEST
            if manifest.name in self._features:
                raise ValueError(f"Duplicate feature plugin name {manifest.name!r}")
            self._features[manifest.name] = (manifest, feature_graph.build_graph(container))

    def enabled_graphs(self, enabled_features: dict[str, bool]) -> dict[str, tuple[str, Any]]:
        """Return enabled graphs keyed by their routing intent."""
        result: dict[str, tuple[str, Any]] = {}
        for name, (manifest, graph) in self._features.items():
            if enabled_features.get(name, manifest.enabled_by_default):
                result[manifest.intent] = (name, graph)
        return result


def build_feature_subgraph(handler: FeatureHandler) -> Any:
    """Compile a one-node graph for an independently replaceable feature."""
    graph = StateGraph(GraphState)
    graph.add_node("execute", handler)
    graph.set_entry_point("execute")
    graph.add_edge("execute", END)
    return graph.compile()


def feature_package_path() -> tuple[list[str], str]:
    """Return import discovery roots for built-in feature plugins."""
    import hr_ai.application.features as features

    return [str(Path(features.__file__).parent)], features.__name__
