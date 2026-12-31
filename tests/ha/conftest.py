"""Run the integration in a real Home Assistant."""

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parents[2]))
import custom_components.atmoslogic  # noqa: E402,F401


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    """Load the integration of this repository."""


@pytest.fixture
def mock_bluetooth_adapters():
    """Not needed here."""
