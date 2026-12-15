"""Modelos SQLAlchemy. Convenciones:

- PK UUID (no secuenciales expuestos).
- Dinero en pesos ENTEROS (BigInteger); tarifas y factores como texto exacto
  (snapshot de Decimal) — nunca float, ni siquiera en SQLite.
- Fechas/horas de negocio en hora local Bogotá; timestamps técnicos en UTC.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Time,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nomina.infraestructura.persistencia.base import Base


def _ahora_utc() -> datetime:
    return datetime.now(UTC)


class UnidadResidencialModel(Base):
    __tablename__ = "unidad_residencial"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    nombre: Mapped[str] = mapped_column(String(200), unique=True)
    nit: Mapped[str] = mapped_column(String(30), default="")
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    # Si descuenta salud/pensión del empleado en la liquidación (opción por unidad).
    descuenta_seguridad_social: Mapped[bool] = mapped_column(Boolean, default=False)
    # Overrides de cálculo (estrategia_extras, factores_override) como JSON.
    config: Mapped[dict] = mapped_column(JSON, default=dict)


class EmpleadoModel(Base):
    __tablename__ = "empleado"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    unidad_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("unidad_residencial.id"))
    nombre: Mapped[str] = mapped_column(String(200))
    tipo_documento: Mapped[str] = mapped_column(String(5), default="CC")
    documento: Mapped[str] = mapped_column(String(20), unique=True)
    cargo: Mapped[str] = mapped_column(String(100))
    salario_base: Mapped[int] = mapped_column(BigInteger)  # pesos enteros
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    # Incapacitado u ocasional: sin auxilio de transporte en la liquidación.
    incapacitado: Mapped[bool] = mapped_column(Boolean, default=False)
    ocasional: Mapped[bool] = mapped_column(Boolean, default=False)
    # Fecha de ingreso (opcional): recorta los días de la prima si cae en el semestre.
    fecha_ingreso: Mapped[date | None] = mapped_column(Date, nullable=True)


class PeriodoLiquidacionModel(Base):
    __tablename__ = "periodo_liquidacion"
    __table_args__ = (UniqueConstraint("fecha_inicio", "fecha_fin"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    fecha_inicio: Mapped[date] = mapped_column(Date)
    fecha_fin: Mapped[date] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(10), default="abierto")


class TurnoModel(Base):
    __tablename__ = "turno"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    empleado_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empleado.id"), index=True)
    fecha: Mapped[date] = mapped_column(Date, index=True)  # día en que INICIA
    hora_inicio: Mapped[time] = mapped_column(Time)
    hora_fin: Mapped[time] = mapped_column(Time)  # <= inicio ⇒ cruza medianoche
    # «Jornada ordinaria»: el turno se registró para cuadrar las horas de la
    # quincena, no porque se trabajara. NULL = turno normal. Si trae valor, esos
    # primeros minutos no pagan recargo dominical/festivo ni nocturno y solo el
    # excedente se reconoce como hora extra.
    minutos_jornada_ordinaria: Mapped[int | None] = mapped_column(Integer, nullable=True)


class NovedadDiaModel(Base):
    """Novedad de un día sin turno del cuadro de turnos: `incapacidad` o
    `no_laboro`. Sin fila = descanso. Le quita ese día al auxilio de transporte
    (ver `dominio/valores/novedad_dia.py`). Va por fecha, no por periodo: un día
    pertenece a una sola quincena."""

    __tablename__ = "novedad_dia"
    __table_args__ = (UniqueConstraint("empleado_id", "fecha"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    empleado_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empleado.id"), index=True)
    fecha: Mapped[date] = mapped_column(Date, index=True)
    tipo: Mapped[str] = mapped_column(String(12))


class ParametroLegalModel(Base):
    __tablename__ = "parametro_legal"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    codigo: Mapped[str] = mapped_column(String(50), index=True)
    valor: Mapped[str] = mapped_column(String(50))
    vigente_desde: Mapped[date] = mapped_column(Date)
    vigente_hasta: Mapped[date | None] = mapped_column(Date, nullable=True)
    norma: Mapped[str] = mapped_column(String(200), default="")


class FestivoModel(Base):
    __tablename__ = "festivo"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    fecha: Mapped[date] = mapped_column(Date, unique=True)
    nombre: Mapped[str] = mapped_column(String(100), default="")
    # True: festivo manual adicional; False: anula un festivo calculado por ley
    es_festivo: Mapped[bool] = mapped_column(Boolean, default=True)


class LiquidacionModel(Base):
    __tablename__ = "liquidacion"
    __table_args__ = (UniqueConstraint("periodo_id", "unidad_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    periodo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("periodo_liquidacion.id"))
    unidad_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("unidad_residencial.id"))
    version: Mapped[int] = mapped_column(Integer)
    # snapshot de TODOS los parámetros al liquidar: reproducibilidad histórica
    parametros_snapshot: Mapped[list] = mapped_column(JSON, default=list)
    creada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_ahora_utc)

    empleados: Mapped[list[LiquidacionEmpleadoModel]] = relationship(
        back_populates="liquidacion", cascade="all, delete-orphan", order_by="LiquidacionEmpleadoModel.nombre_empleado"
    )


class LiquidacionEmpleadoModel(Base):
    """Snapshot por empleado: nombre y salario al momento de liquidar."""

    __tablename__ = "liquidacion_empleado"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    liquidacion_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("liquidacion.id"), index=True)
    empleado_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empleado.id"))
    nombre_empleado: Mapped[str] = mapped_column(String(200))
    salario_mensual: Mapped[int] = mapped_column(BigInteger)
    tarifa_hora: Mapped[str] = mapped_column(String(30))  # Decimal exacto como texto
    # Alarma (no es un valor liquidado): minutos no-extra por encima de lo que el
    # salario cubre. Ver `Liquidacion.minutos_sin_hora_base`.
    minutos_sin_hora_base: Mapped[int] = mapped_column(Integer, default=0)
    # DIAS LAB / INCAPACIDAD del comprobante. NULL = liquidación anterior al dato.
    dias_laborados: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dias_incapacidad: Mapped[int | None] = mapped_column(Integer, nullable=True)

    liquidacion: Mapped[LiquidacionModel] = relationship(back_populates="empleados")
    conceptos: Mapped[list[ConceptoLiquidadoModel]] = relationship(
        back_populates="liquidacion_empleado", cascade="all, delete-orphan",
        order_by="ConceptoLiquidadoModel.orden",
    )


class UsuarioModel(Base):
    __tablename__ = "usuario"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    hash_password: Mapped[str] = mapped_column(String(255))  # Argon2id
    rol: Mapped[str] = mapped_column(String(10))
    activo: Mapped[bool] = mapped_column(Boolean, default=True)


class SesionModel(Base):
    """Sesiones con expiración. Se guarda el SHA-256 del token, nunca el token."""

    __tablename__ = "sesion"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id"), index=True)
    expira_en: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    creada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_ahora_utc)


class AuditoriaModel(Base):
    """Registro append-only (RF7): triggers de BD bloquean UPDATE y DELETE."""

    __tablename__ = "auditoria"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    usuario_email: Mapped[str] = mapped_column(String(200))
    accion: Mapped[str] = mapped_column(String(40))
    entidad: Mapped[str] = mapped_column(String(40))
    entidad_id: Mapped[str] = mapped_column(String(80), default="")
    antes: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    despues: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_ahora_utc)


class ConceptoLiquidadoModel(Base):
    __tablename__ = "concepto_liquidado"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    liquidacion_empleado_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("liquidacion_empleado.id"), index=True
    )
    orden: Mapped[int] = mapped_column(Integer, default=0)
    tipo: Mapped[str] = mapped_column(String(12), default="devengado")  # devengado | deduccion
    codigo: Mapped[str] = mapped_column(String(50))
    nombre: Mapped[str] = mapped_column(String(100))
    minutos: Mapped[int] = mapped_column(Integer)
    tarifa_hora: Mapped[str | None] = mapped_column(String(30), nullable=True)
    factor: Mapped[str | None] = mapped_column(String(15), nullable=True)
    componentes: Mapped[dict] = mapped_column(JSON, default=dict)
    valor: Mapped[int] = mapped_column(BigInteger)  # pesos enteros

    liquidacion_empleado: Mapped[LiquidacionEmpleadoModel] = relationship(
        back_populates="conceptos"
    )


class ConceptoManualModel(Base):
    """Devengado o deducción cargado a mano por empleado y periodo
    (ej. cuota de manejo, préstamo). Se aplica al liquidar."""

    __tablename__ = "concepto_manual"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    empleado_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empleado.id"), index=True)
    periodo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("periodo_liquidacion.id"), index=True)
    tipo: Mapped[str] = mapped_column(String(12), default="devengado")  # devengado | deduccion
    nombre: Mapped[str] = mapped_column(String(100))
    valor: Mapped[int] = mapped_column(BigInteger)  # pesos enteros
    salarial: Mapped[bool] = mapped_column(Boolean, default=False)  # suma al IBC (solo devengados)


class AjusteQuincenaModel(Base):
    """Marcas manuales (desde el cuadro de turnos) por empleado y periodo que
    afectan cómo se liquida esa quincena:

    - `quincena_incompleta`: el empleado no laboró todas las horas (incapacidad,
      ausencia, ingreso/retiro a mitad de periodo) → las horas ordinarias se
      liquidan sobre lo trabajado, no sobre el tope legal completo.
    - `sin_extras`: el empleado concentró horas para descansar otros días, pero
      no superó el presupuesto quincenal → no se le cobran horas extra por turno.
      Fuerza la estrategia `presupuesto_quincenal` (extra solo sobre el excedente
      de las horas de la quincena); los recargos nocturno/dominical se mantienen.
    - `auxilio_por_dias_laborados`: el auxilio de transporte se paga por días
      (`mensual/30 × (15 − días incapacitados / no laborados / no remunerados)`).
      Manda sobre `incapacitado`/`ocasional`: marcado, el auxilio se paga aunque
      esos estados normalmente lo quiten por completo.
    - `pagar_dia_31`: la quincena se paga siempre como 15 días; en los meses de 31
      días, marcado, las horas no-extra del 31 se reconocen aparte a hora base.
    - `no_devengar_auxilio`: excepción contable puntual — no se paga auxilio de
      transporte esa quincena, sin importar `incapacitado`/`ocasional` ni
      `auxilio_por_dias_laborados`.
    - `no_descontar_seguridad_social`: excepción contable puntual — no se descuentan
      salud ni pensión esa quincena, aunque la unidad tenga
      `descuenta_seguridad_social=True`.
    - `dias_no_remunerados`: días de permiso o licencia sin sueldo; cada uno le
      quita al tiempo ordinario y al auxilio un día de mes comercial.
    """

    __tablename__ = "ajuste_quincena"
    __table_args__ = (UniqueConstraint("empleado_id", "periodo_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    empleado_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empleado.id"), index=True)
    periodo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("periodo_liquidacion.id"), index=True)
    quincena_incompleta: Mapped[bool] = mapped_column(Boolean, default=False)
    sin_extras: Mapped[bool] = mapped_column(Boolean, default=False)
    auxilio_por_dias_laborados: Mapped[bool] = mapped_column(Boolean, default=False)
    pagar_dia_31: Mapped[bool] = mapped_column(Boolean, default=False)
    no_devengar_auxilio: Mapped[bool] = mapped_column(Boolean, default=False)
    no_descontar_seguridad_social: Mapped[bool] = mapped_column(Boolean, default=False)
    dias_no_remunerados: Mapped[int] = mapped_column(Integer, default=0)
