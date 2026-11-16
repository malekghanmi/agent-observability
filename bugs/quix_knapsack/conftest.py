import pytest


def pytest_configure(config):
    pytest.use_correct = False
    pytest.run_slow = False
