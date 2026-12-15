"""Prima de servicios (CST art. 306, mod. Ley 1788/2016).

Un mes de salario por año —`prima_dias_salario_anio` días, hoy 30—, pagadero la
mitad a más tardar el 30 de junio y la otra mitad a más tardar el 20 de diciembre,
proporcional al tiempo trabajado en el semestre:

    prima = base_mensual × días / 360        (con 30 días de salario por año)

- **Días:** días comerciales (mes de 30) desde el inicio del semestre —o la fecha de
  ingreso, si cae dentro— hasta el fin del semestre (30-jun / 31-dic), tope 180,
  menos los días a descontar (licencias no remuneradas, suspensiones). Las
  vacaciones y las incapacidades NO se descuentan: el contrato no se suspende.
- **Base:** salario variable (recargos, extras) → promedio de lo devengado en el
  semestre, más el auxilio de transporte. Sin historia → salario + auxilio mensual.
- **No es salario** (CST art. 307): no entra al IBC ni a las apropiaciones.

Puro: sin I/O. La historia de devengados la trae el caso de uso.
"""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from nomina.dominio.entidades.concepto_liquidado import ConceptoLiquidado
from nomina.dominio.puertos.parametros import ProveedorParametros

CODIGO_PRIMA = "prima_servicios"
NOMBRE_PRIMA = "PRIMA DE SERVICIOS"

# Mes y año comerciales de la nómina colombiana.
_DIAS_MES = 30
_DIAS_ANIO = 12 * _DIAS_MES
DIAS_SEMESTRE = 6 * _DIAS_MES

# Meses en que se paga cada mitad.
MESES_PRIMA = frozenset({6, 12})


def es_mes_de_prima(fecha: date) -> bool:
    return fecha.month in MESES_PRIMA


def semestre_de(fecha: date) -> tuple[date, date]:
    """(inicio, fin) del semestre calendario que contiene `fecha`."""
    if fecha.month <= 6:
        return date(fecha.year, 1, 1), date(fecha.year, 6, 30)
    return date(fecha.year, 7, 1), date(fecha.year, 12, 31)


def _dia_comercial(fecha: date) -> int:
    """Día en mes de 30: el 31 vale 30 y el último día de febrero completa a 30."""
    if fecha.day == calendar.monthrange(fecha.year, fecha.month)[1]:
        return _DIAS_MES
    return min(fecha.day, _DIAS_MES)


def dias_comerciales(desde: date, hasta: date) -> int:
    """Días entre `desde` y `hasta`, ambos inclusive, contados en meses de 30."""
    if hasta < desde:
        return 0
    meses = (hasta.year - desde.year) * 12 + (hasta.month - desde.month)
    d1 = min(desde.day, _DIAS_MES)
    return max(0, meses * _DIAS_MES + _dia_comercial(hasta) - d1 + 1)


def dias_prima(
    semestre: tuple[date, date], fecha_ingreso: date | None, dias_descontar: int = 0
) -> int:
    """Días del semestre que causan prima: desde el inicio (o el ingreso) al fin,
    menos los días a descontar. Entre 0 y 180."""
    inicio, fin = semestre
    if fecha_ingreso is not None and fecha_ingreso > fin:
        return 0
    desde = max(inicio, fecha_ingreso) if fecha_ingreso else inicio
    dias = min(DIAS_SEMESTRE, dias_comerciales(desde, fin))
    return max(0, dias - max(0, dias_descontar))


def base_promedio(
    devengados_quincenas: Sequence[Decimal], salario_mensual: Decimal, auxilio_mensual: Decimal
) -> Decimal:
    """Base mensual de la prima: promedio de lo devengado por quincena (salario,
    recargos, extras y auxilio) × 2. Sin quincenas liquidadas, salario + auxilio."""
    if not devengados_quincenas:
        return salario_mensual + auxilio_mensual
    return sum(devengados_quincenas, Decimal(0)) / len(devengados_quincenas) * 2


def redondear_pesos(valor: Decimal) -> Decimal:
    return valor.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def factor_diario(parametros: ProveedorParametros, fecha: date) -> Decimal:
    """Fracción de la base mensual que causa cada día: `días_salario_año / 30 / 360`
    (hoy 1/360). La UI la usa para recalcular el valor mientras se edita el cuadro."""
    return parametros.prima_dias_salario_anio(fecha) / _DIAS_MES / _DIAS_ANIO


def liquidar_prima(
    base_mensual: Decimal,
    dias: int,
    parametros: ProveedorParametros,
    fecha: date,
    dias_descontados: int = 0,
) -> ConceptoLiquidado:
    """Concepto PRIMA DE SERVICIOS: `base × días × (días_salario_año / 30) / 360`.

    `fecha` es la del periodo en que se paga (resuelve el parámetro vigente)."""
    valor = base_mensual * Decimal(dias) * factor_diario(parametros, fecha)
    return ConceptoLiquidado(
        codigo=CODIGO_PRIMA,
        nombre=NOMBRE_PRIMA,
        minutos=0,
        valor=redondear_pesos(valor),
        componentes={
            "dias": Decimal(dias),
            "dias_descontados": Decimal(dias_descontados),
            "base_mensual": redondear_pesos(base_mensual),
        },
    )
