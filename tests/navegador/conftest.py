"""Navegador real (Chrome, ya instalado) contra la app como proceso real."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, sync_playwright

from tests.humo.conftest import clave_humo, servidor, token_sync_humo

__all__ = ["clave_humo", "servidor", "token_sync_humo"]


@pytest.fixture(scope="package")
def navegador() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        abierto = playwright.chromium.launch(channel="chrome")
        yield abierto
        abierto.close()
