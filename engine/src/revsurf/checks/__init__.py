"""Deterministic verification checks: tests, structure map, and near-duplicate reuse."""

from revsurf.checks.reuse import check_near_duplicates
from revsurf.checks.structure import check_structure
from revsurf.checks.tests import TestRunResult, discover_and_run_tests

__all__ = [
    "TestRunResult",
    "check_near_duplicates",
    "check_structure",
    "discover_and_run_tests",
]
