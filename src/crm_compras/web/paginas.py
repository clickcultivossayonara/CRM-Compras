"""Armado de páginas HTML compartido por las rutas de administración."""

from fastapi import Request, status
from fastapi.responses import RedirectResponse, Response

from crm_compras.dominio.pedido import Rol
from crm_compras.web.rutas_sesion import plantillas
from crm_compras.web.seguridad import CAMPO_CSRF, token_csrf


def pesos(valor: int) -> str:
    """Pesos con punto de miles, como se escriben en Colombia."""
    return f"$ {valor:,}".replace(",", ".")


def limpio(texto: str) -> str:
    """PostgreSQL no admite el carácter nulo en un texto."""
    return texto.replace("\x00", "").strip()


plantillas.env.filters["pesos"] = pesos


def pagina(
    request: Request,
    plantilla: str,
    contexto: dict[str, object],
    errores: list[str] | None = None,
) -> Response:
    codigo = status.HTTP_422_UNPROCESSABLE_CONTENT if errores else status.HTTP_200_OK
    return plantillas.TemplateResponse(
        request,
        plantilla,
        {
            **contexto,
            "errores": errores or [],
            "campo_csrf": CAMPO_CSRF,
            "csrf": token_csrf(request),
            "roles": [r.value for r in Rol],
        },
        status_code=codigo,
    )


def volver(ruta: str) -> RedirectResponse:
    return RedirectResponse(ruta, status.HTTP_303_SEE_OTHER)
