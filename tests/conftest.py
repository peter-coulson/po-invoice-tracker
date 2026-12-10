import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


def pytest_addoption(parser):
    parser.addoption("--openai", action="store_true", help="run tests that call OpenAI")


def pytest_configure(config):
    config.addinivalue_line("markers", "openai: calls the OpenAI API; run with --openai")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--openai"):
        return
    skip = pytest.mark.skip(reason="calls OpenAI; run with --openai")
    for item in items:
        if "openai" in item.keywords:
            item.add_marker(skip)
