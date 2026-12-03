import os

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "docker: needs Docker; runs only with RUN_DOCKER=1")
    config.addinivalue_line("markers", "swift: needs the Swift toolchain; runs only with RUN_SWIFT=1")


def pytest_collection_modifyitems(config, items):
    gated = {"docker": "RUN_DOCKER", "swift": "RUN_SWIFT"}
    for item in items:
        for mark, env in gated.items():
            if mark in item.keywords and os.getenv(env) != "1":
                item.add_marker(pytest.mark.skip(reason=f"{mark} test: set {env}=1 to run"))


@pytest.fixture(autouse=True)
def _no_prompt_cache(monkeypatch):
    """Requests keep their pre-caching shape in tests (system a string, content as sent);
    the caching tests turn it on themselves."""
    import api.config
    monkeypatch.setattr(api.config, "PROMPT_CACHE", False)
