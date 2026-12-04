"""Lectura segura de un ``.xlsx`` subido por un usuario."""

import io
import zipfile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

TAMANO_MAXIMO = 5 * 1024 * 1024
TAMANO_MAXIMO_DESCOMPRIMIDO = 50 * 1024 * 1024
FILAS_MAXIMAS = 2000
COLUMNAS_MAXIMAS = 50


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
