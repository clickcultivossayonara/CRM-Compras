"""Artículos prohibidos de cada jefe (R3.7, D14). Todo cambio queda en la auditoría (D19)."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from crm_compras.datos.administracion import AdministracionError, NoEncontrado
from crm_compras.datos.auditoria import registrar
from crm_compras.datos.modelos import ARTICULO_FORMATO, Articulo, Prohibido


def listar(sesion: Session, jefe_id: int) -> list[Articulo]:
    consulta = (
        select(Articulo)
        .join(Prohibido, Prohibido.articulo_codigo == Articulo.codigo)
        .where(Prohibido.usuario_id == jefe_id)
        .order_by(Articulo.codigo)
    )
    return list(sesion.scalars(consulta))


def agregar(sesion: Session, jefe_id: int, codigo: str) -> None:
    codigo = codigo.strip()
    if not re.fullmatch(ARTICULO_FORMATO, codigo):
        raise AdministracionError(["El código del artículo debe tener 6 dígitos."])
    if sesion.get(Articulo, codigo) is None:
        raise AdministracionError([f"El artículo {codigo} no existe en Softland."])
    if sesion.get(Prohibido, (jefe_id, codigo)):
        raise AdministracionError([f"El artículo {codigo} ya está en su lista."])
    sesion.add(Prohibido(usuario_id=jefe_id, articulo_codigo=codigo))
    registrar(
        sesion,
        usuario_id=jefe_id,
        entidad="prohibido",
        entidad_id=codigo,
        accion="agregar",
        despues={"articulo": codigo},
    )


def quitar(sesion: Session, jefe_id: int, codigo: str) -> None:
    fila = sesion.get(Prohibido, (jefe_id, codigo))
    if fila is None:
        raise NoEncontrado(f"El artículo {codigo} no está en su lista.")
    sesion.delete(fila)
    registrar(
        sesion,
        usuario_id=jefe_id,
        entidad="prohibido",
        entidad_id=codigo,
        accion="quitar",
        antes={"articulo": codigo},
    )
