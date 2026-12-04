"""Revisión de pedidos por Gerencia y Compras (R4.1 a R4.5)."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from crm_compras.datos.modelos import Linea, Pedido, Usuario
from crm_compras.datos.pedidos import (
    LineaGuardada,
    PedidoNoEncontrado,
    cambiar_estado,
    lineas_guardadas,
)
from crm_compras.datos.saldos import saldos_de
from crm_compras.datos.usuarios import UsuarioSesion
from crm_compras.dominio import pedido as reglas
from crm_compras.dominio.calendario import Semana, semana_de
from crm_compras.dominio.pedido import Estado, Rol
from crm_compras.dominio.presupuesto import Exceso, excesos

# Lo que cada rol tiene por atender. Compras conserva los aprobados hasta exportarlos.
ESTADOS_DE_LA_BANDEJA = {
    Rol.GERENTE: (Estado.PENDIENTE_GERENCIA,),
    Rol.COMPRADOR: (Estado.ENVIADO, Estado.APROBADO),
}


@dataclass(frozen=True)
class ExcesoDePartida:
    partida: str
    semana: Semana
    exceso: Exceso


def bandeja(sesion: Session, rol: Rol) -> list[tuple[Pedido, str]]:
    """Pedidos por atender, con el nombre de su jefe; primero el que lleva más tiempo."""
    estados = [estado.value for estado in ESTADOS_DE_LA_BANDEJA[rol]]
    filas = sesion.execute(
        select(Pedido, Usuario.nombre)
        .join(Usuario, Usuario.id == Pedido.jefe_id)
        .where(Pedido.estado.in_(estados))
        .order_by(Pedido.enviado_en, Pedido.id)
    )
    return [(pedido, nombre) for pedido, nombre in filas]


def obtener(sesion: Session, pedido_id: int, *, bloquear: bool = False) -> Pedido:
    """Cualquier pedido ya enviado; un borrador solo lo ve su jefe."""
    consulta = select(Pedido).where(Pedido.id == pedido_id, Pedido.estado != Estado.BORRADOR.value)
    if bloquear:
        consulta = consulta.with_for_update().execution_options(populate_existing=True)
    pedido = sesion.scalars(consulta).first()
    if pedido is None:
        raise PedidoNoEncontrado(f"No existe el pedido {pedido_id}.")
    return pedido


def excesos_de(sesion: Session, pedido_id: int) -> list[ExcesoDePartida]:
    """Partidas y semanas en que el pedido pide más de lo disponible (R4.1)."""
    usos: dict[int, dict[Semana, int]] = {}
    partidas = {}
    for guardada in lineas_guardadas(sesion, pedido_id):
        linea = guardada.linea
        partidas[linea.partida_id] = guardada.partida
        semanas = usos.setdefault(linea.partida_id, {})
        semana = semana_de(linea.fecha_requerida)
        semanas[semana] = semanas.get(semana, 0) + (linea.valor or 0)
    resultado = []
    for partida_id, semanas in usos.items():
        partida = partidas[partida_id]
        saldo = saldos_de(sesion, partida.anio, [partida_id], sin_pedido=pedido_id)[partida_id]
        lineas = [(semana.numero - 1, valor) for semana, valor in semanas.items()]
        resultado += [
            ExcesoDePartida(
                f"{partida.rubro} / {partida.area}", Semana(partida.anio, e.posicion + 1), e
            )
            for e in excesos(saldo.asignado, saldo.consumido, lineas)
        ]
    return resultado


def problemas_de_catalogo(lineas: Sequence[LineaGuardada]) -> list[str]:
    """Lo que Softland inactivó después del envío (R4.3)."""
    problemas = []
    for guardada in lineas:
        for nombre, dato in (
            ("artículo", guardada.articulo),
            ("centro de costo", guardada.centro),
        ):
            if not dato.activo:
                problemas.append(f"El {nombre} {dato.codigo} quedó inactivo en Softland.")
    return problemas


def aprobar(sesion: Session, revisor: UsuarioSesion, pedido_id: int, justificacion: str) -> None:
    pedido = obtener(sesion, pedido_id, bloquear=True)
    nuevo = reglas.aprobar(Estado(pedido.estado), revisor.rol, justificacion)
    problemas = problemas_de_catalogo(lineas_guardadas(sesion, pedido_id))
    if problemas:
        raise ValueError("No se puede aprobar. " + " ".join(problemas))
    if revisor.rol is Rol.GERENTE:
        pedido.justificacion_gerencia = justificacion
    cambiar_estado(sesion, pedido, nuevo, revisor.id, "aprobar")


def rechazar(sesion: Session, revisor: UsuarioSesion, pedido_id: int, motivo: str) -> None:
    pedido = obtener(sesion, pedido_id, bloquear=True)
    nuevo = reglas.rechazar(Estado(pedido.estado), revisor.rol, motivo)
    pedido.motivo = motivo
    cambiar_estado(sesion, pedido, nuevo, revisor.id, "rechazar")


def anular(sesion: Session, revisor: UsuarioSesion, pedido_id: int, motivo: str) -> None:
    pedido = obtener(sesion, pedido_id, bloquear=True)
    nuevo = reglas.anular(Estado(pedido.estado), motivo)
    pedido.motivo = motivo
    cambiar_estado(sesion, pedido, nuevo, revisor.id, "anular")


def total(sesion: Session, pedido_id: int) -> int:
    valores = sesion.scalars(select(Linea.valor).where(Linea.pedido_id == pedido_id))
    return sum(valor or 0 for valor in valores)
