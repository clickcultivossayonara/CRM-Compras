"""Humo: la aplicación arranca como proceso real y responde."""

import httpx2


def test_la_aplicacion_arranca_y_responde_salud(servidor: str) -> None:
    respuesta = httpx2.get(f"{servidor}/salud", timeout=5)
    assert respuesta.status_code == 200
    assert respuesta.json() == {"estado": "ok"}


def test_la_documentacion_de_la_api_carga(servidor: str) -> None:
    assert httpx2.get(f"{servidor}/openapi.json", timeout=5).status_code == 200
