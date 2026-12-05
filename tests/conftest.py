"""Pytest hooks for the whole tests/ tree (legacy + unit)."""

from tests.deferred_ci import pytest_collection_modifyitems

__all__ = ["pytest_collection_modifyitems"]