"""T4.2 · Asignado por semana de un año completo y posición de la semana de hoy."""

from datetime import date

import pytest

from crm_compras.dominio.presupuesto import asignado_anual, posicion_de_hoy


def test_cada_mes_se_reparte_en_sus_semanas() -> None:
    # 2026 tiene 53 semanas: enero, 5 (jueves 1 al 29) y febrero, 4.
    asignado = asignado_anual(2026, {1: 503, 2: 400, 12: 50})
    assert len(asignado) == 53
    assert asignado[:10] == [100, 100, 100, 100, 103, 100, 100, 100, 100, 0]
    assert asignado[-5:] == [10] * 5
    assert sum(asignado) == 953


def test_sin_valores_todo_es_cero() -> None:
    assert asignado_anual(2025, {}) == [0] * 52


@pytest.mark.parametrize(
    ("hoy", "posicion"),
    [
        (date(2026, 1, 1), 0),
        (date(2026, 12, 4), 48),
        # El 01/01/2027 es de la semana 53 de 2026.
        (date(2027, 1, 1), 52),
        # Antes y después del año: la primera y la última semana.
        (date(2025, 6, 1), 0),
        (date(2027, 6, 1), 52),
    ],
)
def test_posicion_de_hoy(hoy: date, posicion: int) -> None:
    assert posicion_de_hoy(2026, hoy) == posicion
