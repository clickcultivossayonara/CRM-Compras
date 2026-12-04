"""Reparto y control del presupuesto por semana (reglas D5 y D9).

Los valores de una partida van en listas por semana del año: la posición i es la semana i + 1.
"""

from collections.abc import Mapping, Sequence
from datetime import date
from itertools import accumulate
from typing import NamedTuple

from crm_compras.dominio.calendario import semana_de, semanas_del_mes

SEMANAS_VALIDAS = (4, 5)


class Exceso(NamedTuple):
    """Lo que un pedido pide de más en una semana (posición i = semana i + 1)."""

    posicion: int
    pedido: int
    disponible: int
    exceso: int


def repartir_mes(valor_mes: int, n_semanas: int) -> list[int]:
    """Divide el valor del mes entre sus semanas; el residuo va a la última semana."""
    if n_semanas not in SEMANAS_VALIDAS:
        raise ValueError(f"Un mes tiene 4 o 5 semanas, no {n_semanas}.")
    if valor_mes < 0:
        raise ValueError(f"El valor del mes no puede ser negativo: {valor_mes}.")
    cuota, residuo = divmod(valor_mes, n_semanas)
    return [cuota] * (n_semanas - 1) + [cuota + residuo]


def asignado_anual(anio: int, valores: Mapping[int, int]) -> list[int]:
    """Valor asignado a cada semana del año a partir del valor de cada mes."""
    return [
        semana
        for mes in range(1, 13)
        for semana in repartir_mes(valores.get(mes, 0), len(semanas_del_mes(anio, mes)))
    ]


def posicion_de_hoy(anio: int, hoy: date) -> int:
    """Posición de la semana de hoy; en otro año, la primera o la última semana de este."""
    semana = semana_de(hoy)
    if semana.anio == anio:
        return semana.numero - 1
    return 0 if semana.anio < anio else len(asignado_anual(anio, {})) - 1


def saldos(asignado: Sequence[int], consumido: Sequence[int]) -> list[int]:
    """Saldo acumulado de cada semana: lo asignado menos lo consumido hasta esa semana."""
    if len(asignado) != len(consumido):
        raise ValueError("Lo asignado y lo consumido deben tener las mismas semanas.")
    return list(accumulate(a - c for a, c in zip(asignado, consumido, strict=True)))


def disponibles(asignado: Sequence[int], consumido: Sequence[int]) -> list[int]:
    """Disponible de cada semana: el menor saldo desde esa semana hasta el fin del año."""
    return list(accumulate(reversed(saldos(asignado, consumido)), min))[::-1]


def cabe(
    asignado: Sequence[int], consumido: Sequence[int], lineas: Sequence[tuple[int, int]]
) -> bool:
    """Indica si las líneas de un pedido (posición de la semana, valor) caben sin aprobación.

    Las líneas se evalúan juntas: se suman por semana y cabe si ningún saldo queda negativo
    desde la primera semana afectada hasta el fin del año. Equivale a exigir, línea por
    línea, valor ≤ disponible de su semana.
    """
    if not lineas:
        return True
    consumo = list(consumido)
    for semana, valor in lineas:
        if not 0 <= semana < len(consumo):
            raise ValueError(f"La semana {semana + 1} está fuera del año.")
        consumo[semana] += valor
    primera = min(semana for semana, _ in lineas)
    return disponibles(asignado, consumo)[primera] >= 0


def excesos(
    asignado: Sequence[int], consumido: Sequence[int], lineas: Sequence[tuple[int, int]]
) -> list[Exceso]:
    """Semanas en que las líneas superan lo disponible; cada una descuenta de las siguientes."""
    consumo = list(consumido)
    resultado = []
    for semana, valor in sorted(lineas):
        disponible = max(0, disponibles(asignado, consumo)[semana])
        if valor > disponible:
            resultado.append(Exceso(semana, valor, disponible, valor - disponible))
        consumo[semana] += valor
    return resultado
