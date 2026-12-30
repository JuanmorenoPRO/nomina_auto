"""Endpoints de la API con autorización por roles (verificada en backend):

- operador:  ingresar/eliminar turnos y consultar.
- contadora: además liquidar, exportar, gestionar entidades y periodos.
- admin:     además parámetros legales, festivos y usuarios (rutas_auth).

Toda escritura sensible queda en la auditoría append-only.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from nomina.aplicacion.casos_uso.actualizar_parametro import ActualizarParametro
from nomina.aplicacion.casos_uso.cerrar_quincena import CerrarQuincena
from nomina.aplicacion.casos_uso.exportar_liquidacion import ExportarLiquidacion
from nomina.aplicacion.casos_uso.importar_turnos import (
    ImportarTurnos,
    ReporteImportacion,
)
from nomina.aplicacion.casos_uso.liquidar_quincena import EntradaPrima, LiquidarQuincena
from nomina.aplicacion.casos_uso.previa_prima import PreviaPrima
from nomina.aplicacion.casos_uso.marcar_novedad_dia import MarcarNovedadDia
from nomina.aplicacion.casos_uso.marcar_periodo_liquidado import MarcarPeriodoLiquidado
from nomina.aplicacion.casos_uso.registrar_turno import RegistrarTurno
from nomina.dominio.entidades.concepto_liquidado import (
    ConceptoManual,
    ConceptoManualRegistrado,
)
from nomina.dominio.entidades.empleado import Empleado
from nomina.dominio.entidades.parametro_legal import (
    ConjuntoParametros,
    incoherencias_horas_quincena,
)
from nomina.dominio.entidades.periodo_liquidacion import EstadoPeriodo, PeriodoLiquidacion
from nomina.dominio.entidades.unidad_residencial import ConfiguracionUnidad, UnidadResidencial
from nomina.dominio.servicios.calendario_festivos import festivos_por_ley
from nomina.infraestructura.api import schemas, traductores
from nomina.infraestructura.excel.exportador import exportar_liquidacion_excel
from nomina.infraestructura.excel.importador import (
    TAMANO_MAXIMO as TAMANO_MAXIMO_PLANTILLA,
)
from nomina.infraestructura.excel.importador import leer_plantilla_turnos
from nomina.infraestructura.excel.plantilla_turnos import (
    generar_plantilla_turnos,
    nombre_archivo_plantilla,
)
from nomina.infraestructura.persistencia.base import sesion
from nomina.infraestructura.persistencia.repositorios import (
    RepositorioAjustesQuincenaSQL,
    RepositorioNovedadesDiaSQL,
    RepositorioConceptosManualesSQL,
    RepositorioEmpleadosSQL,
    RepositorioFestivosSQL,
    RepositorioLiquidacionesSQL,
    RepositorioParametrosSQL,
    RepositorioPeriodosSQL,
    RepositorioTurnosSQL,
    RepositorioUnidadesSQL,
)
from nomina.infraestructura.seguridad.auditoria import auditar
from nomina.infraestructura.seguridad.auth import (
    UsuarioAdmin,
    UsuarioContadora,
    UsuarioOperador,
)

Sesion = Annotated[Session, Depends(sesion, scope="function")]

router = APIRouter()


@router.get("/salud")
def salud() -> dict[str, str]:
    return {"estado": "ok"}


# --- Unidades residenciales ---


def _config_de_schema(cfg: schemas.UnidadConfig) -> ConfiguracionUnidad:
    return ConfiguracionUnidad(
        estrategia_extras=cfg.estrategia_extras,
        factores_override={k: Decimal(v) for k, v in cfg.factores_override.items()},
        conceptos_fijos=tuple(
            ConceptoManual(
                nombre=c.nombre, valor=Decimal(c.valor), tipo=c.tipo, salarial=c.salarial
            )
            for c in cfg.conceptos_fijos
        ),
    )


@router.post("/unidades", response_model=schemas.UnidadRespuesta, status_code=201)
def crear_unidad(datos: schemas.UnidadCrear, usuario: UsuarioContadora, session: Sesion):
    unidad = UnidadResidencial(
        id=uuid4(),
        nombre=datos.nombre,
        nit=datos.nit,
        descuenta_seguridad_social=datos.descuenta_seguridad_social,
        config=_config_de_schema(datos.config),
    )
    RepositorioUnidadesSQL(session).guardar(unidad)
    auditar(session, usuario.email, "crear", "unidad", str(unidad.id),
            despues={"nombre": unidad.nombre, "nit": unidad.nit,
                     "descuenta_seguridad_social": unidad.descuenta_seguridad_social})
    return traductores.unidad_a_schema(unidad)


@router.get("/unidades", response_model=list[schemas.UnidadRespuesta])
def listar_unidades(usuario: UsuarioOperador, session: Sesion):
    return [traductores.unidad_a_schema(u) for u in RepositorioUnidadesSQL(session).listar()]


@router.patch("/unidades/{unidad_id}", response_model=schemas.UnidadRespuesta)
def actualizar_unidad(
    unidad_id: UUID, datos: schemas.UnidadActualizar, usuario: UsuarioContadora, session: Sesion
):
    repo = RepositorioUnidadesSQL(session)
    unidad = repo.obtener(unidad_id)
    if unidad is None:
        raise HTTPException(404, "No existe la unidad residencial")
    from dataclasses import replace

    cambios: dict = {}
    if datos.nombre is not None:
        cambios["nombre"] = datos.nombre
    if datos.nit is not None:
        cambios["nit"] = datos.nit
    if datos.activa is not None:
        cambios["activa"] = datos.activa
    if datos.descuenta_seguridad_social is not None:
        cambios["descuenta_seguridad_social"] = datos.descuenta_seguridad_social
    if datos.config is not None:
        cambios["config"] = _config_de_schema(datos.config)
    actualizada = replace(unidad, **cambios)
    repo.guardar(actualizada)
    auditar(session, usuario.email, "actualizar", "unidad", str(unidad_id),
            despues={"descuenta_seguridad_social": actualizada.descuenta_seguridad_social,
                     "activa": actualizada.activa})
    return traductores.unidad_a_schema(actualizada)


# --- Empleados ---


@router.post("/empleados", response_model=schemas.EmpleadoRespuesta, status_code=201)
def crear_empleado(datos: schemas.EmpleadoCrear, usuario: UsuarioContadora, session: Sesion):
    if RepositorioUnidadesSQL(session).obtener(datos.unidad_id) is None:
        raise HTTPException(404, "No existe la unidad residencial")
    empleado = Empleado(
        id=uuid4(),
        unidad_id=datos.unidad_id,
        nombre=datos.nombre,
        tipo_documento=datos.tipo_documento,
        documento=datos.documento,
        cargo=datos.cargo,
        salario_base=Decimal(datos.salario_base),
        fecha_ingreso=datos.fecha_ingreso,
    )
    RepositorioEmpleadosSQL(session).guardar(empleado)
    auditar(session, usuario.email, "crear", "empleado", str(empleado.id),
            despues={"nombre": empleado.nombre, "documento": empleado.documento,
                     "salario_base": datos.salario_base})
    return traductores.empleado_a_schema(empleado)


@router.get("/empleados", response_model=list[schemas.EmpleadoRespuesta])
def listar_empleados(usuario: UsuarioOperador, session: Sesion, unidad_id: UUID | None = None):
    empleados = RepositorioEmpleadosSQL(session).listar(unidad_id=unidad_id)
    return [traductores.empleado_a_schema(e) for e in empleados]


@router.patch("/empleados/{empleado_id}", response_model=schemas.EmpleadoRespuesta)
def actualizar_empleado(
    empleado_id: UUID, datos: schemas.EmpleadoActualizar, usuario: UsuarioContadora, session: Sesion
):
    from dataclasses import replace

    repo = RepositorioEmpleadosSQL(session)
    empleado = repo.obtener(empleado_id)
    if empleado is None:
        raise HTTPException(404, "No existe el empleado")
    cambios: dict = {}
    if datos.nombre is not None:
        cambios["nombre"] = datos.nombre
    if datos.tipo_documento is not None:
        cambios["tipo_documento"] = datos.tipo_documento
    if datos.documento is not None:
        cambios["documento"] = datos.documento
    if datos.cargo is not None:
        cambios["cargo"] = datos.cargo
    if datos.salario_base is not None:
        cambios["salario_base"] = Decimal(datos.salario_base)
    if datos.activo is not None:
        cambios["activo"] = datos.activo
    if datos.incapacitado is not None:
        cambios["incapacitado"] = datos.incapacitado
    if datos.ocasional is not None:
        cambios["ocasional"] = datos.ocasional
    # Se puede borrar enviando null: por eso se mira si vino, no si es None.
    if "fecha_ingreso" in datos.model_fields_set:
        cambios["fecha_ingreso"] = datos.fecha_ingreso
    actualizado = replace(empleado, **cambios)
    repo.guardar(actualizado)
    auditar(session, usuario.email, "actualizar", "empleado", str(empleado_id),
            despues={k: str(v) for k, v in cambios.items()})
    return traductores.empleado_a_schema(actualizado)


@router.delete("/empleados/{empleado_id}", status_code=204)
def eliminar_empleado(empleado_id: UUID, usuario: UsuarioContadora, session: Sesion):
    from sqlalchemy.exc import IntegrityError

    repo = RepositorioEmpleadosSQL(session)
    empleado = repo.obtener(empleado_id)
    if empleado is None:
        raise HTTPException(404, "No existe el empleado")
    try:
        repo.eliminar(empleado_id)
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            409,
            "No se puede eliminar: el empleado tiene turnos, liquidaciones o conceptos "
            "manuales registrados. Márquelo como inactivo en su lugar.",
        ) from None
    auditar(session, usuario.email, "eliminar", "empleado", str(empleado_id),
            antes={"nombre": empleado.nombre, "documento": empleado.documento})


# --- Conceptos manuales (devengados/deducciones por empleado y periodo) ---


@router.get("/conceptos-manuales", response_model=list[schemas.ConceptoManualRespuesta])
def listar_conceptos_manuales(
    usuario: UsuarioOperador, session: Sesion,
    empleado_id: UUID | None = None, periodo_id: UUID | None = None,
):
    registros = RepositorioConceptosManualesSQL(session).listar(
        empleado_id=empleado_id, periodo_id=periodo_id
    )
    return [
        schemas.ConceptoManualRespuesta(
            id=r.id, empleado_id=r.empleado_id, periodo_id=r.periodo_id,
            tipo=r.concepto.tipo, nombre=r.concepto.nombre,
            valor=int(r.concepto.valor), salarial=r.concepto.salarial,
        )
        for r in registros
    ]


@router.post("/conceptos-manuales", response_model=schemas.ConceptoManualRespuesta, status_code=201)
def crear_concepto_manual(
    datos: schemas.ConceptoManualCrear, usuario: UsuarioContadora, session: Sesion
):
    if RepositorioEmpleadosSQL(session).obtener(datos.empleado_id) is None:
        raise HTTPException(404, "No existe el empleado")
    if RepositorioPeriodosSQL(session).obtener(datos.periodo_id) is None:
        raise HTTPException(404, "No existe el periodo")
    registrado = ConceptoManualRegistrado(
        id=uuid4(), empleado_id=datos.empleado_id, periodo_id=datos.periodo_id,
        concepto=ConceptoManual(
            nombre=datos.nombre, valor=Decimal(datos.valor),
            tipo=datos.tipo, salarial=datos.salarial,
        ),
    )
    RepositorioConceptosManualesSQL(session).guardar(registrado)
    auditar(session, usuario.email, "crear", "concepto_manual", str(registrado.id),
            despues={"empleado_id": str(datos.empleado_id), "periodo_id": str(datos.periodo_id),
                     "tipo": datos.tipo, "nombre": datos.nombre, "valor": datos.valor})
    return schemas.ConceptoManualRespuesta(
        id=registrado.id, empleado_id=datos.empleado_id, periodo_id=datos.periodo_id,
        tipo=datos.tipo, nombre=datos.nombre, valor=datos.valor, salarial=datos.salarial,
    )


@router.delete("/conceptos-manuales/{concepto_id}", status_code=204)
def eliminar_concepto_manual(concepto_id: UUID, usuario: UsuarioContadora, session: Sesion):
    if not RepositorioConceptosManualesSQL(session).eliminar(concepto_id):
        raise HTTPException(404, "No existe el concepto manual")
    auditar(session, usuario.email, "eliminar", "concepto_manual", str(concepto_id))


# --- Periodos de liquidación ---


@router.post("/periodos", response_model=schemas.PeriodoRespuesta, status_code=201)
def crear_periodo(datos: schemas.PeriodoCrear, usuario: UsuarioContadora, session: Sesion):
    periodo = PeriodoLiquidacion(
        id=uuid4(), fecha_inicio=datos.fecha_inicio, fecha_fin=datos.fecha_fin
    )
    RepositorioPeriodosSQL(session).guardar(periodo)
    return traductores.periodo_a_schema(periodo)


@router.get("/periodos", response_model=list[schemas.PeriodoRespuesta])
def listar_periodos(usuario: UsuarioOperador, session: Sesion):
    return [traductores.periodo_a_schema(p) for p in RepositorioPeriodosSQL(session).listar()]


@router.patch("/periodos/{periodo_id}", response_model=schemas.PeriodoRespuesta)
def actualizar_periodo(
    periodo_id: UUID, datos: schemas.PeriodoActualizar, usuario: UsuarioContadora, session: Sesion
):
    from dataclasses import replace

    repo = RepositorioPeriodosSQL(session)
    periodo = repo.obtener(periodo_id)
    if periodo is None:
        raise HTTPException(404, "No existe el periodo")
    if periodo.estado != EstadoPeriodo.ABIERTO:
        raise HTTPException(409, "Solo se pueden editar periodos en estado abierto")
    cambios: dict = {}
    if datos.fecha_inicio is not None:
        cambios["fecha_inicio"] = datos.fecha_inicio
    if datos.fecha_fin is not None:
        cambios["fecha_fin"] = datos.fecha_fin
    actualizado = replace(periodo, **cambios)
    repo.guardar(actualizado)
    auditar(session, usuario.email, "actualizar", "periodo", str(periodo_id),
            despues={"fecha_inicio": str(actualizado.fecha_inicio),
                     "fecha_fin": str(actualizado.fecha_fin)})
    return traductores.periodo_a_schema(actualizado)


@router.post("/periodos/{periodo_id}/reabrir", response_model=schemas.PeriodoRespuesta)
def reabrir_periodo(periodo_id: UUID, usuario: UsuarioContadora, session: Sesion):
    repo = RepositorioPeriodosSQL(session)
    periodo = repo.obtener(periodo_id)
    if periodo is None:
        raise HTTPException(404, "No existe el periodo")
    reabierto = periodo.con_estado(EstadoPeriodo.ABIERTO)  # cerrado ⇒ ValueError
    repo.guardar(reabierto)
    auditar(session, usuario.email, "reabrir", "periodo", str(periodo_id),
            antes={"estado": periodo.estado.value}, despues={"estado": "abierto"})
    return traductores.periodo_a_schema(reabierto)


@router.post("/periodos/{periodo_id}/liquidar-periodo", response_model=schemas.PeriodoRespuesta)
def marcar_periodo_liquidado(periodo_id: UUID, usuario: UsuarioContadora, session: Sesion):
    """Marca TODO el periodo como liquidado (paso explícito tras liquidar las unidades)."""
    caso = MarcarPeriodoLiquidado(
        periodos=RepositorioPeriodosSQL(session),
        liquidaciones=RepositorioLiquidacionesSQL(session),
    )
    marcado = caso.ejecutar(periodo_id)
    auditar(session, usuario.email, "liquidar-periodo", "periodo", str(periodo_id),
            despues={"estado": "liquidado"})
    return traductores.periodo_a_schema(marcado)


@router.post("/periodos/{periodo_id}/cerrar", response_model=schemas.PeriodoRespuesta)
def cerrar_periodo(periodo_id: UUID, usuario: UsuarioContadora, session: Sesion):
    """Cierre definitivo: el periodo queda en solo lectura para siempre."""
    cerrado = CerrarQuincena(periodos=RepositorioPeriodosSQL(session)).ejecutar(periodo_id)
    auditar(session, usuario.email, "cerrar", "periodo", str(periodo_id),
            antes={"estado": "liquidado"}, despues={"estado": "cerrado"})
    return traductores.periodo_a_schema(cerrado)


@router.get("/periodos/{periodo_id}/turnos", response_model=list[schemas.TurnoRespuesta])
def turnos_del_periodo(
    periodo_id: UUID, usuario: UsuarioOperador, session: Sesion, unidad_id: UUID | None = None
):
    """Grilla quincenal: turnos de todos los empleados (de la unidad) en el periodo."""
    periodo = RepositorioPeriodosSQL(session).obtener(periodo_id)
    if periodo is None:
        raise HTTPException(404, "No existe el periodo")
    turnos_repo = RepositorioTurnosSQL(session)
    resultado = []
    for empleado in RepositorioEmpleadosSQL(session).listar(unidad_id=unidad_id):
        registrados = turnos_repo.de_empleado_entre(
            empleado.id, periodo.fecha_inicio, periodo.fecha_fin
        )
        resultado.extend(traductores.turno_a_schema(t) for t in registrados)
    return resultado


@router.get("/ajustes-quincena", response_model=schemas.AjusteQuincenaRespuesta)
def obtener_ajuste_quincena(
    empleado_id: UUID, periodo_id: UUID, usuario: UsuarioOperador, session: Sesion
):
    """Marcas del empleado en esta quincena (desde el cuadro de turnos):
    `quincena_incompleta` (liquidar sobre lo trabajado), `sin_extras` (no cobrar
    extra por turno; solo sobre el excedente del presupuesto quincenal),
    `auxilio_por_dias_laborados` (pagar el auxilio de transporte por días: 15 menos
    los días incapacitados / no laborados / no remunerados), `pagar_dia_31` (reconocer
    aparte las horas del día 31, que el presupuesto de 15 días no cubre),
    `no_devengar_auxilio` y `no_descontar_seguridad_social` (excepciones contables
    puntuales: no pagar el auxilio o no descontar salud/pensión esa quincena) y
    `dias_no_remunerados` (permiso o licencia sin sueldo: descuenta esos días del
    tiempo ordinario y del auxilio)."""
    repo = RepositorioAjustesQuincenaSQL(session)
    return schemas.AjusteQuincenaRespuesta(
        empleado_id=empleado_id,
        periodo_id=periodo_id,
        quincena_incompleta=repo.quincena_incompleta(empleado_id, periodo_id),
        sin_extras=repo.sin_extras(empleado_id, periodo_id),
        auxilio_por_dias_laborados=repo.auxilio_por_dias_laborados(empleado_id, periodo_id),
        pagar_dia_31=repo.pagar_dia_31(empleado_id, periodo_id),
        no_devengar_auxilio=repo.no_devengar_auxilio(empleado_id, periodo_id),
        no_descontar_seguridad_social=repo.no_descontar_seguridad_social(
            empleado_id, periodo_id
        ),
        dias_no_remunerados=repo.dias_no_remunerados(empleado_id, periodo_id),
    )


@router.put("/ajustes-quincena", response_model=schemas.AjusteQuincenaRespuesta)
def marcar_ajuste_quincena(
    empleado_id: UUID,
    periodo_id: UUID,
    datos: schemas.AjusteQuincenaActualizar,
    usuario: UsuarioOperador,
    session: Sesion,
):
    if RepositorioEmpleadosSQL(session).obtener(empleado_id) is None:
        raise HTTPException(404, "No existe el empleado")
    if RepositorioPeriodosSQL(session).obtener(periodo_id) is None:
        raise HTTPException(404, "No existe el periodo")
    repo = RepositorioAjustesQuincenaSQL(session)
    repo.marcar(
        empleado_id,
        periodo_id,
        quincena_incompleta=datos.quincena_incompleta,
        sin_extras=datos.sin_extras,
        auxilio_por_dias_laborados=datos.auxilio_por_dias_laborados,
        pagar_dia_31=datos.pagar_dia_31,
        no_devengar_auxilio=datos.no_devengar_auxilio,
        no_descontar_seguridad_social=datos.no_descontar_seguridad_social,
        dias_no_remunerados=datos.dias_no_remunerados,
    )
    incompleta = repo.quincena_incompleta(empleado_id, periodo_id)
    sin_extras = repo.sin_extras(empleado_id, periodo_id)
    auxilio_por_dias = repo.auxilio_por_dias_laborados(empleado_id, periodo_id)
    dia_31 = repo.pagar_dia_31(empleado_id, periodo_id)
    no_auxilio = repo.no_devengar_auxilio(empleado_id, periodo_id)
    no_seg_social = repo.no_descontar_seguridad_social(empleado_id, periodo_id)
    dias_no_remunerados = repo.dias_no_remunerados(empleado_id, periodo_id)
    auditar(session, usuario.email, "actualizar", "ajuste_quincena", f"{empleado_id}:{periodo_id}",
            despues={"quincena_incompleta": incompleta, "sin_extras": sin_extras,
                     "auxilio_por_dias_laborados": auxilio_por_dias, "pagar_dia_31": dia_31,
                     "no_devengar_auxilio": no_auxilio,
                     "no_descontar_seguridad_social": no_seg_social,
                     "dias_no_remunerados": dias_no_remunerados})
    return schemas.AjusteQuincenaRespuesta(
        empleado_id=empleado_id, periodo_id=periodo_id,
        quincena_incompleta=incompleta, sin_extras=sin_extras,
        auxilio_por_dias_laborados=auxilio_por_dias, pagar_dia_31=dia_31,
        no_devengar_auxilio=no_auxilio, no_descontar_seguridad_social=no_seg_social,
        dias_no_remunerados=dias_no_remunerados,
    )


@router.get("/novedades-dia", response_model=list[schemas.NovedadDia])
def listar_novedades_dia(
    periodo_id: UUID,
    usuario: UsuarioOperador,
    session: Sesion,
    empleado_id: UUID | None = None,
    unidad_id: UUID | None = None,
):
    """Días sin turno marcados como `incapacidad` o `no_laboro` en la quincena, de
    un empleado (`empleado_id`) o de los empleados activos de una unidad
    (`unidad_id`). Los días que no aparecen son descansos. Cada uno le quita un día
    (`mensual/30`) al auxilio de transporte."""
    periodo = RepositorioPeriodosSQL(session).obtener(periodo_id)
    if periodo is None:
        raise HTTPException(404, "No existe el periodo")
    if empleado_id is not None:
        ids = [empleado_id]
    elif unidad_id is not None:
        ids = [
            e.id
            for e in RepositorioEmpleadosSQL(session).listar(unidad_id=unidad_id, solo_activos=True)
        ]
    else:
        raise HTTPException(400, "Indique empleado_id o unidad_id")
    repo = RepositorioNovedadesDiaSQL(session)
    return [
        schemas.NovedadDia(empleado_id=eid, fecha=f, tipo=t)
        for eid in ids
        for f, t in sorted(
            repo.de_empleado_entre(eid, periodo.fecha_inicio, periodo.fecha_fin).items()
        )
    ]


@router.put("/novedades-dia", status_code=204)
def marcar_novedad_dia(datos: schemas.NovedadDiaMarcar, usuario: UsuarioOperador, session: Sesion):
    """Marca un día sin turno como `incapacidad` / `no_laboro`, o lo devuelve a
    descanso con `tipo: null`. El periodo debe estar abierto y el día sin turnos."""
    repo = RepositorioNovedadesDiaSQL(session)
    antes = repo.de_empleado_entre(datos.empleado_id, datos.fecha, datos.fecha).get(datos.fecha)
    MarcarNovedadDia(
        empleados=RepositorioEmpleadosSQL(session),
        periodos=RepositorioPeriodosSQL(session),
        turnos=RepositorioTurnosSQL(session),
        novedades=repo,
    ).ejecutar(datos.empleado_id, datos.fecha, datos.tipo)
    auditar(session, usuario.email, "actualizar", "novedad_dia",
            f"{datos.empleado_id}:{datos.fecha.isoformat()}",
            antes={"tipo": antes}, despues={"tipo": datos.tipo})


# --- Turnos ---


@router.post("/turnos", response_model=schemas.TurnoRespuesta, status_code=201)
def registrar_turno(datos: schemas.TurnoCrear, usuario: UsuarioOperador, session: Sesion):
    caso = RegistrarTurno(
        empleados=RepositorioEmpleadosSQL(session),
        periodos=RepositorioPeriodosSQL(session),
        turnos=RepositorioTurnosSQL(session),
    )
    registrado = caso.ejecutar(
        datos.empleado_id, datos.fecha, datos.hora_inicio, datos.hora_fin,
        minutos_jornada_ordinaria=datos.minutos_jornada_ordinaria,
    )
    auditar(session, usuario.email, "crear", "turno", str(registrado.id),
            despues={"empleado_id": str(datos.empleado_id), "fecha": datos.fecha.isoformat(),
                     "hora_inicio": str(datos.hora_inicio), "hora_fin": str(datos.hora_fin),
                     "minutos_jornada_ordinaria": datos.minutos_jornada_ordinaria})
    return traductores.turno_a_schema(registrado)


@router.patch("/turnos/{turno_id}/jornada-ordinaria", response_model=schemas.TurnoRespuesta)
def marcar_jornada_ordinaria(
    turno_id: UUID,
    datos: schemas.TurnoJornadaOrdinaria,
    usuario: UsuarioOperador,
    session: Sesion,
):
    """Marca (o desmarca, con `null`) la jornada ordinaria de un turno existente.

    En la grilla el turno se crea escribiendo las horas y la casilla se marca
    después, por eso es un PATCH y no parte del POST.
    """
    repo = RepositorioTurnosSQL(session)
    registrado = repo.obtener(turno_id)
    if registrado is None:
        raise HTTPException(404, "No existe el turno")

    periodo = RepositorioPeriodosSQL(session).que_contiene(registrado.turno.fecha)
    if periodo is None or periodo.estado is not EstadoPeriodo.ABIERTO:
        raise HTTPException(400, "El periodo del turno no está abierto: reábralo para corregirlo")

    antes = registrado.turno.minutos_jornada_ordinaria
    actualizado = replace(
        registrado,
        turno=replace(
            registrado.turno, minutos_jornada_ordinaria=datos.minutos_jornada_ordinaria
        ),
    )
    repo.guardar(actualizado)
    auditar(session, usuario.email, "actualizar", "turno", str(turno_id),
            antes={"minutos_jornada_ordinaria": antes},
            despues={"minutos_jornada_ordinaria": datos.minutos_jornada_ordinaria})
    return traductores.turno_a_schema(actualizado)


@router.delete("/turnos/{turno_id}", status_code=204)
def eliminar_turno(turno_id: UUID, usuario: UsuarioOperador, session: Sesion):
    repo = RepositorioTurnosSQL(session)
    turno = repo.obtener(turno_id)
    if turno is None or not repo.eliminar(turno_id):
        raise HTTPException(404, "No existe el turno")
    auditar(session, usuario.email, "eliminar", "turno", str(turno_id),
            antes={"empleado_id": str(turno.empleado_id), "fecha": turno.turno.fecha.isoformat(),
                   "hora_inicio": str(turno.turno.hora_inicio),
                   "hora_fin": str(turno.turno.hora_fin)})


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _festivos_del_periodo(session: Session, periodo: PeriodoLiquidacion) -> frozenset[date]:
    agregados, anulados = RepositorioFestivosSQL(session).ajustes()
    del_calendario = {
        f
        for anio in {periodo.fecha_inicio.year, periodo.fecha_fin.year}
        for f in festivos_por_ley(anio)
        if f not in anulados
    }
    return frozenset(del_calendario | set(agregados))


@router.get("/periodos/{periodo_id}/turnos/plantilla")
def descargar_plantilla_turnos(
    periodo_id: UUID,
    unidad_id: UUID,
    usuario: UsuarioOperador,
    session: Sesion,
    empleado_id: UUID | None = None,
) -> Response:
    """Plantilla de turnos en Excel (una hoja por empleado, una fila por día),
    ya llena con los turnos que hay en la base: sirve de respaldo del cuadro de
    turnos y es el archivo que se vuelve a subir para importar.

    Solo empleados activos, que son los únicos que la importación acepta. Con
    `empleado_id` se descarga la hoja de un solo empleado (desde su tarjeta).
    """
    periodo = RepositorioPeriodosSQL(session).obtener(periodo_id)
    if periodo is None:
        raise HTTPException(404, "No existe el periodo")
    unidad = RepositorioUnidadesSQL(session).obtener(unidad_id)
    if unidad is None:
        raise HTTPException(404, "No existe la unidad")

    empleados = RepositorioEmpleadosSQL(session).listar(unidad_id=unidad_id, solo_activos=True)
    uno: Empleado | None = None
    if empleado_id is not None:
        empleados = [e for e in empleados if e.id == empleado_id]
        if not empleados:
            raise HTTPException(404, "No hay un empleado activo con ese id en la unidad")
        uno = empleados[0]

    turnos_repo = RepositorioTurnosSQL(session)
    ajustes = RepositorioAjustesQuincenaSQL(session)
    turnos = {
        e.id: turnos_repo.de_empleado_entre(e.id, periodo.fecha_inicio, periodo.fecha_fin)
        for e in empleados
    }
    marcas = {
        e.id: {
            "quincena_incompleta": ajustes.quincena_incompleta(e.id, periodo_id),
            "sin_extras": ajustes.sin_extras(e.id, periodo_id),
            "auxilio_por_dias_laborados": ajustes.auxilio_por_dias_laborados(e.id, periodo_id),
            "pagar_dia_31": ajustes.pagar_dia_31(e.id, periodo_id),
        }
        for e in empleados
    }

    contenido = generar_plantilla_turnos(
        unidad, periodo, empleados, turnos, _festivos_del_periodo(session, periodo), marcas
    )
    nombre = nombre_archivo_plantilla(unidad, periodo, uno)
    auditar(session, usuario.email, "exportar", "plantilla_turnos", f"{unidad_id}:{periodo_id}")
    return Response(
        content=contenido,
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


def _reporte_a_schema(reporte: ReporteImportacion) -> schemas.ReporteImportacionRespuesta:
    return schemas.ReporteImportacionRespuesta(
        aplicado=reporte.aplicado,
        hojas=[
            schemas.HojaImportadaRespuesta(
                hoja=h.hoja,
                documento=h.documento,
                empleado=h.empleado,
                turnos_creados=h.turnos_creados,
                turnos_borrados=h.turnos_borrados,
                horas=f"{h.horas:.2f}",
                marcas=h.marcas,
            )
            for h in reporte.hojas
        ],
        ignoradas=list(reporte.ignoradas),
        errores=[
            schemas.ErrorImportacionRespuesta(hoja=e.hoja, fila=e.fila, mensaje=e.mensaje)
            for e in reporte.errores
        ],
    )


@router.post(
    "/periodos/{periodo_id}/turnos/importar",
    response_model=schemas.ReporteImportacionRespuesta,
)
async def importar_turnos_del_periodo(
    periodo_id: UUID,
    unidad_id: UUID,
    usuario: UsuarioOperador,
    session: Sesion,
    archivo: Annotated[UploadFile, File(description="Plantilla de turnos (.xlsx)")],
    validar_solo: bool = False,
) -> schemas.ReporteImportacionRespuesta:
    """Carga la quincena completa de una unidad desde la plantilla de Excel.

    Es todo o nada: si alguna hoja tiene un error no se guarda nada y el reporte
    dice qué corregir (`aplicado=false`). Con `validar_solo=true` se previsualiza
    sin escribir. Los turnos del periodo de cada empleado que venga en el archivo
    se REEMPLAZAN por los de su hoja; los empleados ausentes no se tocan.
    """
    if archivo.filename and not archivo.filename.lower().endswith(".xlsx"):
        raise HTTPException(
            400,
            "El archivo debe ser un Excel .xlsx. Si es un .xls antiguo, ábralo en "
            "Excel y guárdelo como .xlsx.",
        )
    # Leer con tope: así un archivo enorme no se carga entero en memoria antes
    # de que el lector lo rechace (se pide un byte más para detectar el exceso).
    contenido = await archivo.read(TAMANO_MAXIMO_PLANTILLA + 1)

    caso = ImportarTurnos(
        empleados=RepositorioEmpleadosSQL(session),
        periodos=RepositorioPeriodosSQL(session),
        turnos=RepositorioTurnosSQL(session),
        marcas=RepositorioAjustesQuincenaSQL(session),
        lector=leer_plantilla_turnos,
    )
    reporte = caso.ejecutar(unidad_id, periodo_id, contenido, aplicar=not validar_solo)

    if reporte.aplicado:
        for hoja in reporte.hojas:
            auditar(
                session, usuario.email, "importar", "turno", f"{unidad_id}:{periodo_id}",
                antes={"turnos_borrados": hoja.turnos_borrados},
                despues={
                    "empleado": hoja.empleado,
                    "documento": hoja.documento,
                    "turnos_creados": hoja.turnos_creados,
                    "horas": f"{hoja.horas:.2f}",
                    "marcas": hoja.marcas,
                    "archivo": archivo.filename or "",
                },
            )
    return _reporte_a_schema(reporte)


# --- Parámetros legales (RF5) — solo admin ---


@router.get("/parametros", response_model=list[schemas.ParametroRespuesta])
def listar_parametros(usuario: UsuarioOperador, session: Sesion, fecha: date | None = None):
    """Historial completo, o solo los vigentes en `fecha`."""
    parametros = RepositorioParametrosSQL(session).listar()
    if fecha is not None:
        parametros = [p for p in parametros if p.vigencia.contiene(fecha)]
    return [
        schemas.ParametroRespuesta(
            codigo=p.codigo,
            valor=p.valor,
            vigente_desde=p.vigencia.desde,
            vigente_hasta=p.vigencia.hasta,
            norma=p.norma,
        )
        for p in parametros
    ]


@router.get("/parametros/coherencia", response_model=list[schemas.IncoherenciaRespuesta])
def coherencia_parametros(usuario: UsuarioOperador, session: Sesion):
    """Pares de parámetros acoplados que no cuadran (lista vacía = todo bien).

    Hoy solo `divisor_hora_ordinaria == 2 × horas_quincena`: cambiar uno sin el otro
    hace que el tiempo ordinario deje de pagar salario/2, sin que nada más lo avise.
    Se reporta aquí en vez de rechazarse al arrancar para que una base ya descuadrada
    siga siendo utilizable — justo cuando hay que entrar a corregirla.
    """
    conjunto = ConjuntoParametros(parametros=tuple(RepositorioParametrosSQL(session).listar()))
    return [
        schemas.IncoherenciaRespuesta(desde=i.desde, hasta=i.hasta, detalle=i.detalle)
        for i in incoherencias_horas_quincena(conjunto)
    ]


@router.post("/parametros", response_model=schemas.ParametroRespuesta, status_code=201)
def crear_vigencia_parametro(datos: schemas.ParametroCrear, usuario: UsuarioAdmin, session: Sesion):
    repo = RepositorioParametrosSQL(session)
    anterior = next(
        (p for p in repo.listar() if p.codigo == datos.codigo and p.vigencia.hasta is None),
        None,
    )
    nuevo = ActualizarParametro(parametros=repo).ejecutar(
        datos.codigo, datos.valor, datos.vigente_desde, datos.norma
    )
    auditar(
        session, usuario.email, "nueva_vigencia", "parametro_legal", datos.codigo,
        antes={"valor": anterior.valor, "vigente_desde": anterior.vigencia.desde.isoformat()}
        if anterior else None,
        despues={"valor": nuevo.valor, "vigente_desde": nuevo.vigencia.desde.isoformat(),
                 "norma": nuevo.norma},
    )
    return schemas.ParametroRespuesta(
        codigo=nuevo.codigo,
        valor=nuevo.valor,
        vigente_desde=nuevo.vigencia.desde,
        vigente_hasta=nuevo.vigencia.hasta,
        norma=nuevo.norma,
    )


# --- Festivos (RF4) — escritura solo admin ---


@router.get("/festivos/{anio}", response_model=list[schemas.FestivoRespuesta])
def festivos_del_anio(anio: int, usuario: UsuarioOperador, session: Sesion):
    agregados, anulados = RepositorioFestivosSQL(session).ajustes()
    resultado = [
        schemas.FestivoRespuesta(fecha=f, nombre="", origen="ley")
        for f in festivos_por_ley(anio)
        if f not in anulados
    ]
    resultado += [
        schemas.FestivoRespuesta(fecha=f, nombre="", origen="manual")
        for f in agregados
        if f.year == anio
    ]
    return sorted(resultado, key=lambda f: f.fecha)


@router.put("/festivos", response_model=schemas.FestivoRespuesta)
def ajustar_festivo(datos: schemas.FestivoAjustar, usuario: UsuarioAdmin, session: Sesion):
    """Agrega un festivo manual, o anula uno calculado (es_festivo=false)."""
    RepositorioFestivosSQL(session).agregar_ajuste(datos.fecha, datos.nombre, datos.es_festivo)
    auditar(session, usuario.email, "ajustar", "festivo", datos.fecha.isoformat(),
            despues={"nombre": datos.nombre, "es_festivo": datos.es_festivo})
    return schemas.FestivoRespuesta(fecha=datos.fecha, nombre=datos.nombre, origen="manual")


@router.delete("/festivos/{fecha}", status_code=204)
def quitar_ajuste_festivo(fecha: date, usuario: UsuarioAdmin, session: Sesion):
    if not RepositorioFestivosSQL(session).eliminar_ajuste(fecha):
        raise HTTPException(404, "No hay ajuste manual para esa fecha")
    auditar(session, usuario.email, "quitar_ajuste", "festivo", fecha.isoformat())


# --- Liquidación (RF3/RF6) — contadora ---


def _caso_liquidar(session: Session) -> LiquidarQuincena:
    return LiquidarQuincena(
        periodos=RepositorioPeriodosSQL(session),
        unidades=RepositorioUnidadesSQL(session),
        empleados=RepositorioEmpleadosSQL(session),
        turnos=RepositorioTurnosSQL(session),
        parametros=RepositorioParametrosSQL(session),
        festivos=RepositorioFestivosSQL(session),
        liquidaciones=RepositorioLiquidacionesSQL(session),
        conceptos_manuales=RepositorioConceptosManualesSQL(session),
        ajustes_quincena=RepositorioAjustesQuincenaSQL(session),
        novedades_dia=RepositorioNovedadesDiaSQL(session),
    )


@router.post(
    "/periodos/{periodo_id}/liquidar",
    response_model=schemas.LiquidacionRespuesta,
    status_code=201,
)
def liquidar_periodo(
    periodo_id: UUID, datos: schemas.LiquidarSolicitud, usuario: UsuarioContadora, session: Sesion
):
    primas = (
        {
            p.empleado_id: EntradaPrima(
                dias_descontar=p.dias_descontar, base_mensual=Decimal(p.base_mensual)
            )
            for p in datos.prima
        }
        if datos.prima
        else None
    )
    liquidacion = _caso_liquidar(session).ejecutar(periodo_id, datos.unidad_id, primas)
    despues: dict = {"periodo_id": str(periodo_id), "unidad_id": str(datos.unidad_id),
                     "version": liquidacion.version, "total": int(liquidacion.total)}
    if datos.prima:
        despues["prima"] = [
            {"empleado_id": str(p.empleado_id), "dias_descontar": p.dias_descontar,
             "base_mensual": p.base_mensual}
            for p in datos.prima
        ]
    auditar(session, usuario.email, "liquidar", "liquidacion", str(liquidacion.id),
            despues=despues)
    return traductores.liquidacion_a_schema(liquidacion)


@router.get(
    "/periodos/{periodo_id}/prima/previa",
    response_model=list[schemas.PrimaPreviaRespuesta],
)
def previa_prima(periodo_id: UUID, unidad_id: UUID, usuario: UsuarioContadora, session: Sesion):
    """Cuadro de la prima de servicios (junio/diciembre) antes de liquidar: días,
    días a descontar precargados, base promedio del semestre y valor. No guarda nada."""
    filas = PreviaPrima(
        periodos=RepositorioPeriodosSQL(session),
        empleados=RepositorioEmpleadosSQL(session),
        parametros=RepositorioParametrosSQL(session),
        liquidaciones=RepositorioLiquidacionesSQL(session),
        ajustes_quincena=RepositorioAjustesQuincenaSQL(session),
    ).ejecutar(periodo_id, unidad_id)
    return [
        schemas.PrimaPreviaRespuesta(
            empleado_id=f.empleado.id,
            nombre=f.empleado.nombre,
            documento=f.empleado.documento,
            fecha_ingreso=f.empleado.fecha_ingreso,
            semestre_desde=f.semestre_desde,
            semestre_hasta=f.semestre_hasta,
            dias_semestre=f.dias_semestre,
            dias_descontar=f.dias_descontar,
            dias=f.dias,
            base_mensual=int(f.base_mensual),
            quincenas_promediadas=f.quincenas_promediadas,
            valor=int(f.valor),
            factor_diario=str(f.factor_diario),
        )
        for f in filas
    ]


@router.get("/liquidaciones", response_model=list[schemas.LiquidacionRespuesta])
def listar_liquidaciones(usuario: UsuarioContadora, session: Sesion, periodo_id: UUID | None = None):
    liquidaciones = RepositorioLiquidacionesSQL(session).listar(periodo_id=periodo_id)
    return [traductores.liquidacion_a_schema(liq) for liq in liquidaciones]


@router.get("/liquidaciones/{liquidacion_id}", response_model=schemas.LiquidacionRespuesta)
def obtener_liquidacion(liquidacion_id: UUID, usuario: UsuarioContadora, session: Sesion):
    liquidacion = RepositorioLiquidacionesSQL(session).obtener(liquidacion_id)
    if liquidacion is None:
        raise HTTPException(404, "No existe la liquidación")
    return traductores.liquidacion_a_schema(liquidacion)


@router.delete("/liquidaciones/{liquidacion_id}", status_code=204)
def eliminar_liquidacion(liquidacion_id: UUID, usuario: UsuarioContadora, session: Sesion):
    repo = RepositorioLiquidacionesSQL(session)
    liquidacion = repo.obtener(liquidacion_id)
    if liquidacion is None or not repo.eliminar(liquidacion_id):
        raise HTTPException(404, "No existe la liquidación")
    auditar(session, usuario.email, "eliminar", "liquidacion", str(liquidacion_id),
            antes={"periodo_id": str(liquidacion.periodo.id),
                   "unidad_id": str(liquidacion.unidad.id),
                   "version": liquidacion.version, "total": int(liquidacion.total)})


@router.get("/liquidaciones/{liquidacion_id}/excel")
def descargar_liquidacion_excel(
    liquidacion_id: UUID, usuario: UsuarioContadora, session: Sesion
) -> Response:
    liq_repo = RepositorioLiquidacionesSQL(session)
    liq = liq_repo.obtener(liquidacion_id)
    if liq is None:
        raise HTTPException(404, "No existe la liquidación")

    primera_quincena = None
    tasas_apropiaciones = None
    if liq.periodo.fecha_inicio.day >= 16:
        anio = liq.periodo.fecha_inicio.year
        mes = liq.periodo.fecha_inicio.month
        candidatas = liq_repo.listar_para_unidad(liq.unidad.id)
        for candidata in candidatas:
            if (
                candidata.periodo.fecha_inicio.day < 16
                and candidata.periodo.fecha_inicio.year == anio
                and candidata.periodo.fecha_inicio.month == mes
            ):
                primera_quincena = candidata
                break
        if primera_quincena is not None:
            params = ConjuntoParametros(
                parametros=tuple(RepositorioParametrosSQL(session).listar())
            )
            tasas_apropiaciones = params.tasas_apropiaciones(liq.periodo.fecha_inicio)

    caso = ExportarLiquidacion(
        liquidaciones=liq_repo,
        exportador=exportar_liquidacion_excel,
    )
    contenido, nombre = caso.ejecutar(liquidacion_id, primera_quincena, tasas_apropiaciones)
    auditar(session, usuario.email, "exportar", "liquidacion", str(liquidacion_id))
    return Response(
        content=contenido,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )
