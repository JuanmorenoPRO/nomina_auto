"""Caso de uso: liquidar la quincena de una unidad residencial.

Segmenta y clasifica los turnos de cada empleado activo de la unidad, calcula
los conceptos y persiste una liquidación VERSIONADA con snapshot de los
parámetros usados. Reliquidar nunca sobrescribe: crea la versión siguiente.

Liquidar una unidad NO cierra el periodo: este queda ABIERTO para poder
liquidar otras unidades o corregir turnos sin reabrir. Marcar todo el periodo
como liquidado es un paso explícito aparte (ver `MarcarPeriodoLiquidado`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from nomina.aplicacion.errores import NoEncontradoError, ReglaDeNegocioError
from nomina.dominio.entidades.concepto_liquidado import ConceptoManual, Liquidacion
from nomina.dominio.entidades.empleado import Empleado
from nomina.dominio.entidades.parametro_legal import ConjuntoParametros
from nomina.dominio.entidades.periodo_liquidacion import EstadoPeriodo, PeriodoLiquidacion
from nomina.dominio.entidades.unidad_residencial import UnidadResidencial
from nomina.dominio.puertos.repositorios import (
    RepositorioEmpleados,
    RepositorioFestivos,
    RepositorioParametros,
    RepositorioPeriodos,
    RepositorioTurnos,
    RepositorioUnidades,
)
from nomina.dominio.servicios.calculadora import liquidar
from nomina.dominio.servicios.calendario_festivos import CalendarioFestivos
from nomina.dominio.servicios.clasificador_extras import (
    PRESUPUESTO_QUINCENAL,
    SEMANAL_LEGAL,
    clasificar_extras,
)
from nomina.dominio.servicios.prima import (
    dias_prima,
    es_mes_de_prima,
    liquidar_prima,
    semestre_de,
)
from nomina.dominio.servicios.segmentador import segmentar_turnos
from nomina.dominio.valores.tramo import Tramo


@dataclass(frozen=True)
class EntradaPrima:
    """Lo que la contadora confirma por empleado en el cuadro de la prima.

    `dias_descontar`: licencias no remuneradas / suspensiones del semestre (las
    vacaciones e incapacidades no se descuentan). `base_mensual`: la precalculada por
    `PreviaPrima` (promedio del semestre) o la que ella corrija."""

    dias_descontar: int
    base_mensual: Decimal


@dataclass(frozen=True)
class LiquidacionEmpleado:
    empleado: Empleado
    liquidacion: Liquidacion


@dataclass(frozen=True)
class LiquidacionQuincena:
    id: UUID
    periodo: PeriodoLiquidacion
    unidad: UnidadResidencial
    version: int
    creada_en: datetime
    por_empleado: tuple[LiquidacionEmpleado, ...]

    @property
    def total(self) -> Decimal:
        return sum((le.liquidacion.total for le in self.por_empleado), Decimal(0))


class RepositorioLiquidaciones(Protocol):
    """Puerto de la aplicación: persistir/leer liquidaciones versionadas."""

    def guardar(self, liquidacion: LiquidacionQuincena, parametros_snapshot: list[dict]) -> None: ...
    def obtener(self, id: UUID) -> LiquidacionQuincena | None: ...
    def listar(self, periodo_id: UUID | None = None) -> list[LiquidacionQuincena]: ...
    def ultima_version(self, periodo_id: UUID, unidad_id: UUID) -> int: ...


class RepositorioConceptosManuales(Protocol):
    """Puerto: conceptos manuales (devengados/deducciones) por empleado y periodo."""

    def de_empleado_en_periodo(
        self, empleado_id: UUID, periodo_id: UUID
    ) -> list[ConceptoManual]: ...


class RepositorioAjustesQuincena(Protocol):
    """Puerto: marcas manuales por empleado y periodo desde el cuadro de turnos.

    - `quincena_incompleta`: el empleado no laboró todas las horas (incapacidad,
      ausencia, ingreso/retiro a mitad de periodo).
    - `sin_extras`: no calcular horas extra por turno; solo cobrar extra sobre el
      excedente del presupuesto quincenal (el empleado concentró horas para
      descansar otros días sin superar el tope de la quincena).
    - `auxilio_por_dias_laborados`: pagar el auxilio de transporte por días
      (15 − días incapacitados / no laborados / no remunerados) y pagarlo aunque el
      empleado esté incapacitado u ocasional.
    - `pagar_dia_31`: reconocer aparte las horas no-extra del día 31, que el
      presupuesto de 15 días de la quincena no cubre.
    - `no_devengar_auxilio`: excepción contable puntual — no pagar auxilio de
      transporte esa quincena, sin importar `incapacitado`/`ocasional` ni
      `auxilio_por_dias_laborados`.
    - `no_descontar_seguridad_social`: excepción contable puntual — no descontar
      salud ni pensión esa quincena, aunque la unidad las tenga activadas.
    - `dias_no_remunerados`: días de permiso o licencia sin sueldo; cada uno le
      quita al tiempo ordinario y al auxilio un día de mes comercial."""

    def quincena_incompleta(self, empleado_id: UUID, periodo_id: UUID) -> bool: ...
    def sin_extras(self, empleado_id: UUID, periodo_id: UUID) -> bool: ...
    def auxilio_por_dias_laborados(self, empleado_id: UUID, periodo_id: UUID) -> bool: ...
    def pagar_dia_31(self, empleado_id: UUID, periodo_id: UUID) -> bool: ...
    def no_devengar_auxilio(self, empleado_id: UUID, periodo_id: UUID) -> bool: ...
    def no_descontar_seguridad_social(self, empleado_id: UUID, periodo_id: UUID) -> bool: ...
    def dias_no_remunerados(self, empleado_id: UUID, periodo_id: UUID) -> int: ...


class RepositorioNovedadesDia(Protocol):
    """Puerto: novedad de los días sin turno del cuadro de turnos (incapacidad /
    no laboró). Un día sin novedad es un descanso. Ver `dominio/valores/novedad_dia.py`."""

    def de_empleado_entre(
        self, empleado_id: UUID, desde: date, hasta: date
    ) -> dict[date, str]: ...


@dataclass(frozen=True)
class LiquidarQuincena:
    periodos: RepositorioPeriodos
    unidades: RepositorioUnidades
    empleados: RepositorioEmpleados
    turnos: RepositorioTurnos
    parametros: RepositorioParametros
    festivos: RepositorioFestivos
    liquidaciones: RepositorioLiquidaciones
    conceptos_manuales: RepositorioConceptosManuales
    ajustes_quincena: RepositorioAjustesQuincena
    novedades_dia: RepositorioNovedadesDia

    def ejecutar(
        self,
        periodo_id: UUID,
        unidad_id: UUID,
        primas: dict[UUID, EntradaPrima] | None = None,
    ) -> LiquidacionQuincena:
        """`primas` (opcional, solo en junio y diciembre): empleados a los que se les
        liquida también la prima de servicios en esta quincena, como línea aparte."""
        periodo = self.periodos.obtener(periodo_id)
        if periodo is None:
            raise NoEncontradoError(f"No existe el periodo {periodo_id}")
        if periodo.estado is EstadoPeriodo.CERRADO:
            raise ReglaDeNegocioError("El periodo está cerrado: solo lectura")
        if primas and not es_mes_de_prima(periodo.fecha_inicio):
            raise ReglaDeNegocioError(
                "La prima de servicios solo se liquida en las quincenas de junio y diciembre"
            )
        unidad = self.unidades.obtener(unidad_id)
        if unidad is None:
            raise NoEncontradoError(f"No existe la unidad {unidad_id}")

        lista_parametros = self.parametros.listar()
        conjunto = ConjuntoParametros(parametros=tuple(lista_parametros))
        agregados, anulados = self.festivos.ajustes()
        calendario = CalendarioFestivos(festivos_manuales=agregados, no_festivos=anulados)

        empleados = self.empleados.listar(unidad_id=unidad_id, solo_activos=True)
        if not empleados:
            raise ReglaDeNegocioError("La unidad no tiene empleados activos")

        por_empleado = []
        for empleado in empleados:
            registrados = self.turnos.de_empleado_entre(
                empleado.id, periodo.fecha_inicio, periodo.fecha_fin
            )
            tramos = segmentar_turnos([r.turno for r in registrados], conjunto, calendario)
            # Si se marcó "sin extras" para este empleado en esta quincena, se
            # fuerza la clasificación por presupuesto quincenal (extra solo sobre
            # el excedente del tope legal), ignorando la estrategia de la unidad.
            sin_extras = self.ajustes_quincena.sin_extras(empleado.id, periodo_id)
            estrategia = (
                PRESUPUESTO_QUINCENAL if sin_extras else unidad.config.estrategia_extras
            )
            contexto = self._tramos_semana_previa(
                empleado.id, periodo, estrategia, conjunto, calendario
            )
            clasificados = clasificar_extras(
                tramos,
                conjunto,
                periodo.fecha_inicio,
                estrategia=estrategia,
                tramos_contexto=contexto,
            )
            # Conceptos fijos de la unidad (ej. cuota de manejo) + manuales del empleado.
            manuales = unidad.config.conceptos_fijos + tuple(
                self.conceptos_manuales.de_empleado_en_periodo(empleado.id, periodo_id)
            )
            incompleta = self.ajustes_quincena.quincena_incompleta(empleado.id, periodo_id)
            # El auxilio por días lo calcula el dominio (15 − días que no lo generan);
            # aquí solo se transmite la marca.
            por_dias = self.ajustes_quincena.auxilio_por_dias_laborados(empleado.id, periodo_id)
            # El día 31 queda fuera del presupuesto (la quincena se paga como 15 días);
            # el dominio decide qué horas de ese día reconocer.
            dia_31 = self.ajustes_quincena.pagar_dia_31(empleado.id, periodo_id)
            # Excepciones contables puntuales: ganan sobre cualquier otra regla.
            no_auxilio = self.ajustes_quincena.no_devengar_auxilio(empleado.id, periodo_id)
            no_seg_social = self.ajustes_quincena.no_descontar_seguridad_social(
                empleado.id, periodo_id
            )
            # Días sin turno marcados como incapacidad / no laboró: le quitan días al
            # auxilio. Una marca en un día que tiene turno se ignora (el turno manda:
            # ese día sí se trabajó).
            con_turno = {r.turno.fecha for r in registrados}
            dias_sin_auxilio = {
                fecha: tipo
                for fecha, tipo in self.novedades_dia.de_empleado_entre(
                    empleado.id, periodo.fecha_inicio, periodo.fecha_fin
                ).items()
                if fecha not in con_turno
            }
            resultado = liquidar(
                clasificados,
                empleado.salario_base,
                conjunto,
                periodo.fecha_inicio,
                # La marca manual manda: «por días laborados» paga el auxilio aunque el
                # empleado esté incapacitado u ocasional (se incapacitó a mitad de
                # quincena, pero alcanzó a trabajar unos días y esos sí generan auxilio).
                # Pero
                # `no_devengar_auxilio` es la excepción contable y gana sobre todo lo demás.
                incluir_auxilio_transporte=not no_auxilio
                and (por_dias or not (empleado.incapacitado or empleado.ocasional)),
                auxilio_prorrateado=por_dias,
                factores_override=unidad.config.factores_override,
                conceptos_manuales=manuales,
                descontar_seguridad_social=unidad.descuenta_seguridad_social and not no_seg_social,
                quincena_completa=not incompleta,
                pagar_dia_31=dia_31,
                dias_no_remunerados=self.ajustes_quincena.dias_no_remunerados(
                    empleado.id, periodo_id
                ),
                dias_sin_auxilio=dias_sin_auxilio,
            )
            entrada_prima = (primas or {}).get(empleado.id)
            if entrada_prima is not None:
                # Se agrega después del cálculo: la prima no es salario (CST art. 307),
                # no entra al IBC ni cambia salud/pensión.
                dias = dias_prima(
                    semestre_de(periodo.fecha_inicio),
                    empleado.fecha_ingreso,
                    entrada_prima.dias_descontar,
                )
                prima = liquidar_prima(
                    entrada_prima.base_mensual,
                    dias,
                    conjunto,
                    periodo.fecha_inicio,
                    dias_descontados=entrada_prima.dias_descontar,
                )
                resultado = replace(resultado, conceptos=resultado.conceptos + (prima,))
            por_empleado.append(LiquidacionEmpleado(empleado=empleado, liquidacion=resultado))

        liquidacion = LiquidacionQuincena(
            id=uuid4(),
            periodo=periodo,
            unidad=unidad,
            version=self.liquidaciones.ultima_version(periodo_id, unidad_id) + 1,
            creada_en=datetime.now(UTC),
            por_empleado=tuple(por_empleado),
        )
        snapshot = [
            {
                "codigo": p.codigo,
                "valor": p.valor,
                "vigente_desde": p.vigencia.desde.isoformat(),
                "vigente_hasta": p.vigencia.hasta.isoformat() if p.vigencia.hasta else None,
                "norma": p.norma,
            }
            for p in lista_parametros
        ]
        self.liquidaciones.guardar(liquidacion, snapshot)
        return liquidacion

    def _tramos_semana_previa(
        self,
        empleado_id: UUID,
        periodo: PeriodoLiquidacion,
        estrategia: str,
        parametros: ConjuntoParametros,
        calendario: CalendarioFestivos,
    ) -> list[Tramo]:
        """Tramos de la misma semana ISO que quedaron antes del inicio del periodo.

        `semanal_legal` mide contra la jornada máxima SEMANAL, y la semana no se
        parte donde se parte la quincena: si el periodo arranca un miércoles, lo
        trabajado el lunes y el martes ya gastó presupuesto de esa semana y se
        pagó en la quincena anterior. Estos tramos solo alimentan el acumulado;
        no se liquidan aquí. Las demás estrategias tienen umbral por turno, por
        día o por periodo y no necesitan mirar hacia atrás.
        """
        if estrategia != SEMANAL_LEGAL:
            return []
        lunes = periodo.fecha_inicio - timedelta(days=periodo.fecha_inicio.weekday())
        # Un día más atrás que el lunes: el turno del domingo anterior que cruza
        # medianoche deja tramos en el lunes, y esos sí son de esta semana. Los
        # tramos que caen en la semana anterior van a un acumulado que nadie usa.
        previos = self.turnos.de_empleado_entre(
            empleado_id, lunes - timedelta(days=1), periodo.fecha_inicio - timedelta(days=1)
        )
        return segmentar_turnos([r.turno for r in previos], parametros, calendario)
