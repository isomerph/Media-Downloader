"""UI package.

Python 3.15 lazy imports can leave placeholder objects in module namespaces;
repair them once here so every ``ui.*`` import sees real objects."""

from core.base import repair_lazy_imports

repair_lazy_imports()
