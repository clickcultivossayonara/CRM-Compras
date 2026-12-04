"""T4.1 · Lectura segura del ``.xlsx`` subido."""

import io
import zipfile

import pytest

from crm_compras.dominio.lector_presupuesto import leer_presupuesto
from crm_compras.web import excel
from crm_compras.web.excel import ArchivoInvalidoError, leer_primera_hoja
from crm_compras.web.paginas import pesos
from tests.presupuesto_ficticio import hoja_ficticia, libro


def comprimido(nombre: str, contenido: bytes) -> bytes:
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as archivo:
        archivo.writestr(nombre, contenido)
    return salida.getvalue()


def test_el_archivo_da_lo_mismo_que_la_hoja() -> None:
    leida = leer_presupuesto(leer_primera_hoja(libro(hoja_ficticia())), 2025)
    assert leida == leer_presupuesto(hoja_ficticia(), 2025)
    assert leida.errores == []


@pytest.mark.parametrize(
    "contenido", [b"", b"no es un excel", comprimido("otro.txt", b"hola"), libro([])[:200]]
)
def test_archivo_que_no_es_xlsx(contenido: bytes) -> None:
    with pytest.raises(ArchivoInvalidoError, match="no es un Excel"):
        leer_primera_hoja(contenido)


def test_archivo_de_mas_de_5_mb() -> None:
    with pytest.raises(ArchivoInvalidoError, match="5 MB"):
        leer_primera_hoja(b"x" * (excel.TAMANO_MAXIMO + 1))


def test_contenido_descomprimido_enorme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel, "TAMANO_MAXIMO_DESCOMPRIMIDO", 1000)
    with pytest.raises(ArchivoInvalidoError, match="demasiado grande"):
        leer_primera_hoja(comprimido("bomba.xml", b"0" * 1001))


def test_pesos_con_punto_de_miles() -> None:
    assert pesos(1234567) == "$ 1.234.567"
