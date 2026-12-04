"""Excel de presupuesto ficticio con la estructura del real; los valores son inventados."""

import io
from collections.abc import Sequence

from openpyxl import Workbook

COLUMNAS = "BCDEF"
MESES = ["AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]


def formula(plantilla: str) -> list[object]:
    return [plantilla.format(c=c) for c in COLUMNAS]


def hoja_ficticia() -> list[list[object]]:
    return [
        [],
        ["CONTROL COMPRAS - CULTIVOS FICTICIOS 2025"],
        [],
        ["Semanas ", 4, 4, 5, 4, 4],
        [None, *MESES],
        [None, *["PPTO"] * 5],
        ["MATERIA PRIMA", *formula("=+SUM({c}8,{c}12,{c}15,{c}20,{c}21)")],
        ["ABONOS Y FERTILIZANTES", *formula("=+SUM({c}9:{c}11)")],
        ["POMPON", 1000.4, 1000.5, 1500, 1000, 1000],
        ["ALSTRO", 2000, 2000, 2500, 2000, 2000],
        ["LA CEJA", 3000, 3000, 3500, 3000, 3000],
        ["OTROS QUIMICOS", *formula("=+{c}13+{c}14")],
        ["POSCOSECHA", *[400] * 5],
        ["CULTIVOS (CALDERA y CAMPO)", *[500] * 5],
        ["HERRAMIENTAS", *formula("=+{c}16+{c}17")],
        ["POSCOSECHA", *[600] * 5],
        ["CULTIVOS (CAMPO)", *formula("=+SUM({c}18:{c}19)")],
        ["POMPON LA UNION", *[700] * 5],
        ["LA CEJA", 800, None, 800, 800, 800],
        ["POLIETILENO", *[900] * 5],
        ["PAPELERÍA", *[100] * 5],
        ["PROYECTOS"],
    ]


def libro(hoja: Sequence[Sequence[object]]) -> bytes:
    """La hoja como archivo ``.xlsx``."""
    trabajo = Workbook()
    activa = trabajo.worksheets[0]
    for fila in hoja:
        activa.append(list(fila))
    salida = io.BytesIO()
    trabajo.save(salida)
    return salida.getvalue()
