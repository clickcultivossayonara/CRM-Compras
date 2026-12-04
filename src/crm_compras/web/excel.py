"""Lectura segura de un ``.xlsx`` subido por un usuario y escritura del cargador."""

import io
import zipfile
from collections.abc import Mapping

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils.exceptions import InvalidFileException

from crm_compras.dominio.cargador import ENCABEZADOS, FilaCargador

TAMANO_MAXIMO = 5 * 1024 * 1024
TAMANO_MAXIMO_DESCOMPRIMIDO = 50 * 1024 * 1024
FILAS_MAXIMAS = 2000
COLUMNAS_MAXIMAS = 50

# Formatos y anchos de la plantilla de importación de Softland (D17).
FORMATOS = {"A": "@", "F": "dd/mm/yyyy"}
ANCHOS = {"A": 12, "B": 16.29, "C": 13.14, "D": 27.57, "E": 9.14, "F": 16.14, "G": 30.86}


class ArchivoInvalidoError(ValueError):
    """El archivo no es un ``.xlsx`` que se pueda leer."""


def leer_primera_hoja(contenido: bytes) -> list[tuple[object, ...]]:
    """Filas de la primera hoja, con las fórmulas como texto (así las pide el lector)."""
    if len(contenido) > TAMANO_MAXIMO:
        raise ArchivoInvalidoError("El archivo supera el máximo de 5 MB.")
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as comprimido:
            total = sum(parte.file_size for parte in comprimido.infolist())
        if total > TAMANO_MAXIMO_DESCOMPRIMIDO:
            raise ArchivoInvalidoError("El contenido del archivo es demasiado grande.")
        libro = load_workbook(io.BytesIO(contenido), read_only=True)
        try:
            hoja = libro.worksheets[0]
            return list(
                hoja.iter_rows(max_row=FILAS_MAXIMAS, max_col=COLUMNAS_MAXIMAS, values_only=True)
            )
        finally:
            libro.close()
    except ArchivoInvalidoError:
        raise
    except (
        zipfile.BadZipFile,
        InvalidFileException,
        LookupError,
        OSError,
        SyntaxError,
        TypeError,
        ValueError,
    ) as error:
        raise ArchivoInvalidoError("El archivo no es un Excel .xlsx válido.") from error


def escribir_cargador(hojas: Mapping[str, list[FilaCargador]]) -> bytes:
    """Archivo ``.xlsx`` con los mismos formatos de la plantilla de Softland."""
    libro = Workbook()
    libro.remove(libro.worksheets[0])
    for nombre, filas in hojas.items():
        hoja = libro.create_sheet(nombre)
        hoja.append(ENCABEZADOS)
        for celda in hoja[1]:
            celda.font = Font(bold=True)
        for letra, ancho in ANCHOS.items():
            hoja.column_dimensions[letra].width = ancho
        for numero, fila in enumerate(filas, start=2):
            for columna, valor in enumerate(fila, start=1):
                celda = hoja.cell(numero, columna)
                if isinstance(valor, str):
                    celda.value = ILLEGAL_CHARACTERS_RE.sub("", valor) or None
                    if celda.value is not None:
                        # Un texto que empieza por "=" no se debe guardar como fórmula.
                        celda.data_type = "s"
                else:
                    celda.value = valor
                celda.number_format = FORMATOS.get(celda.column_letter, "General")
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()
