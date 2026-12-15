"""Caso de uso: precalcular la prima de servicios de los empleados de una unidad.

No guarda nada: arma el cuadro que la contadora revisa antes de liquidar (días,
días a descontar, base, valor). Lo que ella confirme viaja a `LiquidarQuincena`
como `EntradaPrima`.

- **Días a descontar** se precargan con los `dias_no_remunerados` marcados en las
  quincenas del semestre (licencias y permisos sin sueldo). Las incapacidades y las
  vacaciones no se descuentan.
- **Base**: promedio de lo devengado por quincena en el semestre —salario, recargos,
  extras, día 31 y auxilio— según la liquidación vigente de cada periodo. No cuentan
  los otros devengados manuales (no se sabe si eran salariales) ni una prima ya
  liquidada. Sin quincenas liquidadas, salario + auxilio mensual.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from nomina.aplicacion.casos_uso.liquidar_quincena import (
    RepositorioAjustesQuincena,
    RepositorioLiquidaciones,
)
from nomina.aplicacion.errores import NoEncontradoError, ReglaDeNegocioError
from nomina.dominio.entidades.empleado import Empleado
from nomina.dominio.entidades.parametro_legal import ConjuntoParametros
from nomina.dominio.puertos.repositorios import (
    RepositorioEmpleados,
    RepositorioParametros,
    RepositorioPeriodos,
)
from nomina.dominio.servicios.prima import (
    CODIGO_PRIMA,
    base_promedio,
    dias_prima,
    es_mes_de_prima,
    factor_diario,
    liquidar_prima,
    redondear_pesos,
    semestre_de,
)

# Conceptos que no entran a la base de la prima.
_FUERA_DE_BASE = frozenset({CODIGO_PRIMA, "otro_devengado"})


@dataclass(frozen=True)
class PrimaEmpleadoPrevia:
    empleado: Empleado
    semestre_desde: date
    semestre_hasta: date
    dias_semestre: int  # antes de descontar
    dias_descontar: int  # precarga: no remunerados del semestre
    dias: int
    base_mensual: Decimal
    quincenas_promediadas: int
    valor: Decimal
    factor_diario: Decimal  # valor = base × días × factor, para recalcular al editar


@dataclass(frozen=True)
class PreviaPrima:
    periodos: RepositorioPeriodos
    empleados: RepositorioEmpleados
    parametros: RepositorioParametros
    liquidaciones: RepositorioLiquidaciones
    ajustes_quincena: RepositorioAjustesQuincena

    def ejecutar(self, periodo_id: UUID, unidad_id: UUID) -> list[PrimaEmpleadoPrevia]:
        periodo = self.periodos.obtener(periodo_id)
        if periodo is None:
            raise NoEncontradoError(f"No existe el periodo {periodo_id}")
        if not es_mes_de_prima(periodo.fecha_inicio):
            raise ReglaDeNegocioError(
                "La prima de servicios solo se liquida en las quincenas de junio y diciembre"
            )
        semestre = semestre_de(periodo.fecha_inicio)
        inicio, fin = semestre
        conjunto = ConjuntoParametros(parametros=tuple(self.parametros.listar()))
        auxilio = conjunto.auxilio_transporte_mensual(periodo.fecha_inicio)

        periodos_semestre = [
            p for p in self.periodos.listar() if inicio <= p.fecha_inicio <= fin
        ]
        devengados: dict[UUID, list[Decimal]] = {}
        for p in periodos_semestre:
            # Reliquidar reemplaza: hay a lo sumo una liquidación por unidad y periodo.
            for liq in self.liquidaciones.listar(periodo_id=p.id):
                for le in liq.por_empleado:
                    devengados.setdefault(le.empleado.id, []).append(
                        sum(
                            (c.valor for c in le.liquidacion.conceptos
                             if c.codigo not in _FUERA_DE_BASE),
                            Decimal(0),
                        )
                    )

        filas = []
        for empleado in self.empleados.listar(unidad_id=unidad_id, solo_activos=True):
            descontar = sum(
                self.ajustes_quincena.dias_no_remunerados(empleado.id, p.id)
                for p in periodos_semestre
            )
            historia = devengados.get(empleado.id, [])
            # En pesos enteros: es lo que se muestra, se edita y vuelve al liquidar, y
            # así el valor de la previa es el mismo que el liquidado.
            base = redondear_pesos(base_promedio(historia, empleado.salario_base, auxilio))
            dias = dias_prima(semestre, empleado.fecha_ingreso, descontar)
            concepto = liquidar_prima(base, dias, conjunto, periodo.fecha_inicio, descontar)
            filas.append(
                PrimaEmpleadoPrevia(
                    empleado=empleado,
                    semestre_desde=inicio,
                    semestre_hasta=fin,
                    dias_semestre=dias_prima(semestre, empleado.fecha_ingreso),
                    dias_descontar=descontar,
                    dias=dias,
                    base_mensual=base,
                    quincenas_promediadas=len(historia),
                    valor=concepto.valor,
                    factor_diario=factor_diario(conjunto, periodo.fecha_inicio),
                )
            )
        return filas
