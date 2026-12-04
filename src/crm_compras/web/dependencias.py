"""Dependencias compartidas por las rutas web."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from crm_compras.datos.usuarios import UsuarioSesion
from crm_compras.dominio.pedido import Rol
from crm_compras.web.seguridad import requiere_roles


def sesion_bd(request: Request) -> Iterator[Session]:
    """Sesión de la base propia para una petición; cada ruta decide cuándo hace commit."""
    with request.app.state.base.sesion() as sesion:
        yield sesion


SesionBD = Annotated[Session, Depends(sesion_bd)]
Administrador = Annotated[UsuarioSesion, Depends(requiere_roles(Rol.ADMINISTRADOR))]
Jefe = Annotated[UsuarioSesion, Depends(requiere_roles(Rol.JEFE))]
Comprador = Annotated[UsuarioSesion, Depends(requiere_roles(Rol.COMPRADOR))]
Revisor = Annotated[UsuarioSesion, Depends(requiere_roles(Rol.GERENTE, Rol.COMPRADOR))]
