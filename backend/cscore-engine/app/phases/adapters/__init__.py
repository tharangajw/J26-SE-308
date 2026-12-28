"""Universal technology adapters for stack-independent evidence collection."""
from app.phases.adapters.base import (
    AdapterMatch,
    DependencyEvidence,
    RouteInventory,
    StaticCallEvidence,
    TechAdapter,
)
from app.phases.adapters.dotnet import DotNetAdapter
from app.phases.adapters.generic import GenericFallbackAdapter
from app.phases.adapters.go_web import GoWebAdapter
from app.phases.adapters.java_spring import JavaSpringAdapter
from app.phases.adapters.node_js import NodeJsAdapter
from app.phases.adapters.python_web import PythonWebAdapter
from app.phases.adapters.registry import AdapterRegistry, DEFAULT_ADAPTER_REGISTRY

__all__ = [
    "AdapterMatch",
    "AdapterRegistry",
    "DEFAULT_ADAPTER_REGISTRY",
    "DependencyEvidence",
    "DotNetAdapter",
    "GenericFallbackAdapter",
    "GoWebAdapter",
    "JavaSpringAdapter",
    "NodeJsAdapter",
    "PythonWebAdapter",
    "RouteInventory",
    "StaticCallEvidence",
    "TechAdapter",
]
