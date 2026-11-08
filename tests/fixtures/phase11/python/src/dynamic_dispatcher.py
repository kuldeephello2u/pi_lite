"""Dynamic invocation candidate (reflection / getattr)."""
from __future__ import annotations
from typing import Any, Dict


class DynamicDispatcher:
    """Dispatches calls dynamically using reflection."""

    def invoke_dynamic(self, target: Any, method_name: str, *args: Any, **kwargs: Any) -> Any:
        """Dynamic method invocation via reflection (getattr). Must be segregated as candidate."""
        method = getattr(target, method_name, None)
        if callable(method):
            return method(*args, **kwargs)
        raise AttributeError(f"Method {method_name} not found")

