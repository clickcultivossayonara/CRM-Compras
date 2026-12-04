"""Punto de entrada de la aplicación web.

Se arranca con ``uvicorn --factory crm_compras.web.app:crear_app``: la configuración y la base
se leen de variables de entorno al crear la app, no al importar el módulo.
"""

from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.sincronizacion import (
    RepositorioSincronizacion,
    RepositorioSincronizacionSQL,
)
from crm_compras.datos.usuarios import RepositorioUsuarios, RepositorioUsuariosSQL
from crm_compras.web import (
    rutas_admin,
    rutas_bandeja,
    rutas_cargador,
    rutas_pedidos,
    rutas_presupuesto,
    rutas_prohibidos,
    rutas_saldo,
    rutas_sesion,
    rutas_sync,
)
from crm_compras.web.configuracion import Configuracion
from crm_compras.web.seguridad import SinSesion

COOKIE_SESION = "crm_sesion"
ESTATICOS = Path(__file__).parent / "estaticos"


def _redirigir_al_login(_request: Request, _error: Exception) -> RedirectResponse:
    return RedirectResponse("/login", status.HTTP_303_SEE_OTHER)


def crear_app(
    configuracion: Configuracion | None = None,
    usuarios: RepositorioUsuarios | None = None,
    base: BaseDatos | None = None,
    sincronizaciones: RepositorioSincronizacion | None = None,
) -> FastAPI:
    configuracion = configuracion or Configuracion.desde_entorno()
    base = base or BaseDatos()
    app = FastAPI(title="CRM-Compras")
    app.state.base = base
    app.state.usuarios = usuarios or RepositorioUsuariosSQL(base)
    app.state.sincronizaciones = sincronizaciones or RepositorioSincronizacionSQL(base)
    app.state.token_sync = configuracion.token_sync
    app.state.clave_secreta = configuracion.clave_secreta
    app.add_middleware(
        SessionMiddleware,
        secret_key=configuracion.clave_secreta,
        session_cookie=COOKIE_SESION,
        max_age=configuracion.duracion_sesion,
        same_site="lax",
        https_only=configuracion.cookies_seguras,
    )
    app.add_exception_handler(SinSesion, _redirigir_al_login)
    app.include_router(rutas_sesion.router)
    app.include_router(rutas_admin.router)
    app.include_router(rutas_presupuesto.router)
    app.include_router(rutas_bandeja.router)
    app.include_router(rutas_cargador.router)
    app.include_router(rutas_pedidos.router)
    app.include_router(rutas_prohibidos.router)
    app.include_router(rutas_saldo.router)
    app.include_router(rutas_sync.router)

    app.mount("/estaticos", StaticFiles(directory=ESTATICOS), name="estaticos")

    @app.get("/salud")
    def salud() -> dict[str, str]:
        return {"estado": "ok"}

    return app
