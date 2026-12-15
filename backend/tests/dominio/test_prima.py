"""Prima de servicios (CST art. 306): días comerciales, base y valor."""

from datetime import date
from decimal import Decimal

import pytest

from nomina.dominio.servicios.prima import (
    CODIGO_PRIMA,
    base_promedio,
    dias_comerciales,
    dias_prima,
    es_mes_de_prima,
    liquidar_prima,
    semestre_de,
)
from nomina.semilla import parametros_semilla

MINIMO_2026 = Decimal(1_750_905)
AUXILIO_2026 = Decimal(249_095)
SEGUNDO_2026 = (date(2026, 7, 1), date(2026, 12, 31))
PRIMERO_2026 = (date(2026, 1, 1), date(2026, 6, 30))


def test_semestres_y_meses_de_pago():
    assert semestre_de(date(2026, 12, 1)) == SEGUNDO_2026
    assert semestre_de(date(2026, 6, 16)) == PRIMERO_2026
    assert es_mes_de_prima(date(2026, 6, 1)) and es_mes_de_prima(date(2026, 12, 16))
    assert not es_mes_de_prima(date(2026, 11, 16))


@pytest.mark.parametrize(
    ("desde", "hasta", "dias"),
    [
        (date(2026, 7, 1), date(2026, 12, 31), 180),  # el 31 vale 30
        (date(2026, 1, 1), date(2026, 6, 30), 180),  # febrero completa a 30
        (date(2026, 10, 1), date(2026, 12, 31), 90),
        (date(2026, 12, 16), date(2026, 12, 31), 15),
        (date(2026, 2, 1), date(2026, 2, 28), 30),
        (date(2026, 7, 31), date(2026, 8, 31), 31),
    ],
)
def test_dias_comerciales(desde, hasta, dias):
    assert dias_comerciales(desde, hasta) == dias


def test_dias_prima_ingreso_y_descuentos():
    assert dias_prima(SEGUNDO_2026, None) == 180
    assert dias_prima(SEGUNDO_2026, date(2020, 3, 5)) == 180  # ingresó antes
    assert dias_prima(SEGUNDO_2026, date(2026, 10, 1)) == 90
    assert dias_prima(SEGUNDO_2026, None, dias_descontar=10) == 170
    assert dias_prima(SEGUNDO_2026, date(2027, 1, 5)) == 0  # aún no ingresaba
    assert dias_prima(SEGUNDO_2026, date(2026, 12, 20), dias_descontar=30) == 0


def test_semestre_completo_con_minimo_2026():
    base = base_promedio([], MINIMO_2026, AUXILIO_2026)
    assert base == Decimal(2_000_000)
    concepto = liquidar_prima(base, 180, parametros_semilla(), date(2026, 12, 1))
    assert concepto.codigo == CODIGO_PRIMA
    assert concepto.valor == Decimal(1_000_000)  # medio mes de base
    assert concepto.componentes["dias"] == 180


def test_proporcional_y_redondeo_una_vez():
    concepto = liquidar_prima(Decimal(2_000_000), 170, parametros_semilla(), date(2026, 12, 1),
                              dias_descontados=10)
    # 2.000.000 × 170 / 360 = 944.444,44 → 944.444
    assert concepto.valor == Decimal(944_444)
    assert concepto.componentes["dias_descontados"] == 10


def test_base_promedia_las_quincenas_con_recargos():
    # Quincenas de 1.150.000 y 1.250.000 (salario + recargos + auxilio) → 2.400.000/mes
    assert base_promedio([Decimal(1_150_000), Decimal(1_250_000)], MINIMO_2026, AUXILIO_2026) == (
        Decimal(2_400_000)
    )
