"""T4.5 · Exceso de un pedido sobre lo disponible, por semana (R4.1)."""

import pytest

from crm_compras.dominio.pedido import Estado, Rol, puede_revisar
from crm_compras.dominio.presupuesto import Exceso, excesos


def test_lo_que_cabe_no_tiene_exceso() -> None:
    assert excesos([100] * 4, [0] * 4, [(1, 200)]) == []


def test_exceso_de_una_semana() -> None:
    assert excesos([100] * 4, [0] * 4, [(1, 250)]) == [Exceso(1, 250, 200, 50)]


def test_las_semanas_se_descuentan_en_orden() -> None:
    # La semana 2 usa 150; para la 4 quedan 250 de los 400.
    assert excesos([100] * 4, [0] * 4, [(3, 300), (1, 150)]) == [Exceso(3, 300, 250, 50)]


def test_sin_disponible_todo_es_exceso() -> None:
    assert excesos([100, 0], [300, 0], [(1, 50)]) == [Exceso(1, 50, 0, 50)]


@pytest.mark.parametrize(
    ("estado", "rol", "puede"),
    [
        (Estado.PENDIENTE_GERENCIA, Rol.GERENTE, True),
        (Estado.PENDIENTE_GERENCIA, Rol.COMPRADOR, False),
        (Estado.ENVIADO, Rol.COMPRADOR, True),
        (Estado.ENVIADO, Rol.GERENTE, False),
        (Estado.APROBADO, Rol.COMPRADOR, False),
    ],
)
def test_quien_revisa_en_cada_estado(estado: Estado, rol: Rol, puede: bool) -> None:
    assert puede_revisar(estado, rol) is puede
