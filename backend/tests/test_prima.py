"""Prima de servicios por la BD y la API: previa, liquidación y Excel."""

from datetime import date, time
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from nomina.aplicacion.casos_uso.liquidar_quincena import EntradaPrima, LiquidarQuincena
from nomina.aplicacion.casos_uso.previa_prima import PreviaPrima
from nomina.aplicacion.casos_uso.registrar_turno import RegistrarTurno
from nomina.aplicacion.errores import ReglaDeNegocioError
from nomina.dominio.entidades.empleado import Empleado
from nomina.dominio.entidades.periodo_liquidacion import PeriodoLiquidacion
from nomina.dominio.entidades.unidad_residencial import UnidadResidencial
from nomina.infraestructura.excel.exportador import exportar_liquidacion_excel
from nomina.infraestructura.persistencia.repositorios import (
    RepositorioAjustesQuincenaSQL,
    RepositorioConceptosManualesSQL,
    RepositorioEmpleadosSQL,
    RepositorioFestivosSQL,
    RepositorioLiquidacionesSQL,
    RepositorioNovedadesDiaSQL,
    RepositorioParametrosSQL,
    RepositorioPeriodosSQL,
    RepositorioTurnosSQL,
    RepositorioUnidadesSQL,
)

MINIMO = Decimal(1_750_905)


def _periodo(session, inicio: date, fin: date) -> PeriodoLiquidacion:
    p = PeriodoLiquidacion(id=uuid4(), fecha_inicio=inicio, fecha_fin=fin)
    RepositorioPeriodosSQL(session).guardar(p)
    return p


@pytest.fixture
def contexto(session):
    unidad = UnidadResidencial(id=uuid4(), nombre="Torre Prima P.H.", nit="900000001")
    RepositorioUnidadesSQL(session).guardar(unidad)
    antiguo = Empleado(id=uuid4(), unidad_id=unidad.id, nombre="ANA ANTIGUA",
                       documento="1001", cargo="vigilante", salario_base=MINIMO)
    nuevo = Empleado(id=uuid4(), unidad_id=unidad.id, nombre="BETO NUEVO",
                     documento="1002", cargo="aseo", salario_base=MINIMO,
                     fecha_ingreso=date(2026, 10, 1))
    for e in (antiguo, nuevo):
        RepositorioEmpleadosSQL(session).guardar(e)
    noviembre = _periodo(session, date(2026, 11, 16), date(2026, 11, 30))
    diciembre = _periodo(session, date(2026, 12, 1), date(2026, 12, 15))
    return unidad, antiguo, nuevo, noviembre, diciembre


def _liquidar(session) -> LiquidarQuincena:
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


def _previa(session) -> PreviaPrima:
    return PreviaPrima(
        periodos=RepositorioPeriodosSQL(session),
        empleados=RepositorioEmpleadosSQL(session),
        parametros=RepositorioParametrosSQL(session),
        liquidaciones=RepositorioLiquidacionesSQL(session),
        ajustes_quincena=RepositorioAjustesQuincenaSQL(session),
    )


def test_previa_sin_historia_usa_minimo_mas_auxilio(session, contexto):
    unidad, antiguo, nuevo, _, diciembre = contexto
    filas = {f.empleado.id: f for f in _previa(session).ejecutar(diciembre.id, unidad.id)}

    assert filas[antiguo.id].dias == 180
    assert filas[antiguo.id].base_mensual == Decimal(2_000_000)
    assert filas[antiguo.id].quincenas_promediadas == 0
    assert filas[antiguo.id].valor == Decimal(1_000_000)
    assert filas[nuevo.id].dias == 90  # ingresó el 1-oct
    assert filas[nuevo.id].valor == Decimal(500_000)


def test_previa_promedia_lo_liquidado_y_precarga_no_remunerados(session, contexto):
    unidad, antiguo, _, noviembre, diciembre = contexto
    # Un domingo nocturno en noviembre: recargos que suben la base.
    RegistrarTurno(
        empleados=RepositorioEmpleadosSQL(session),
        periodos=RepositorioPeriodosSQL(session),
        turnos=RepositorioTurnosSQL(session),
    ).ejecutar(antiguo.id, date(2026, 11, 22), time(18), time(6))
    RepositorioAjustesQuincenaSQL(session).marcar(antiguo.id, noviembre.id, dias_no_remunerados=3)
    liq = _liquidar(session).ejecutar(noviembre.id, unidad.id)
    devengado_nov = next(
        le.liquidacion.total_devengado for le in liq.por_empleado if le.empleado.id == antiguo.id
    )

    fila = next(f for f in _previa(session).ejecutar(diciembre.id, unidad.id)
                if f.empleado.id == antiguo.id)

    assert fila.quincenas_promediadas == 1
    assert fila.base_mensual == devengado_nov * 2
    assert fila.dias_descontar == 3
    assert fila.dias_semestre == 180 and fila.dias == 177


def test_liquidar_con_prima_agrega_la_linea_sin_tocar_aportes(session, contexto):
    unidad, antiguo, nuevo, _, diciembre = contexto
    unidad_ss = UnidadResidencial(id=unidad.id, nombre=unidad.nombre, nit=unidad.nit,
                                  descuenta_seguridad_social=True)
    RepositorioUnidadesSQL(session).guardar(unidad_ss)
    sin_prima = _liquidar(session).ejecutar(diciembre.id, unidad.id)

    con_prima = _liquidar(session).ejecutar(
        diciembre.id, unidad.id,
        {antiguo.id: EntradaPrima(dias_descontar=10, base_mensual=Decimal(2_000_000))},
    )

    por_id = {le.empleado.id: le.liquidacion for le in con_prima.por_empleado}
    antes = {le.empleado.id: le.liquidacion for le in sin_prima.por_empleado}
    prima = next(c for c in por_id[antiguo.id].conceptos if c.codigo == "prima_servicios")
    assert prima.valor == Decimal(944_444)  # 2.000.000 × 170 / 360
    assert por_id[antiguo.id].total_devengado == antes[antiguo.id].total_devengado + prima.valor
    assert por_id[antiguo.id].deducciones == antes[antiguo.id].deducciones  # no es salario
    assert all(c.codigo != "prima_servicios" for c in por_id[nuevo.id].conceptos)

    # Se persiste con sus componentes (para precargar al reliquidar).
    guardada = RepositorioLiquidacionesSQL(session).obtener(con_prima.id)
    le = next(x for x in guardada.por_empleado if x.empleado.id == antiguo.id)
    recuperada = next(c for c in le.liquidacion.conceptos if c.codigo == "prima_servicios")
    assert recuperada.componentes == {"dias": 170, "dias_descontados": 10, "base_mensual": 2_000_000}


def test_prima_fuera_de_junio_y_diciembre_se_rechaza(session, contexto):
    unidad, antiguo, _, noviembre, _ = contexto
    with pytest.raises(ReglaDeNegocioError, match="junio y diciembre"):
        _liquidar(session).ejecutar(
            noviembre.id, unidad.id,
            {antiguo.id: EntradaPrima(dias_descontar=0, base_mensual=Decimal(2_000_000))},
        )
    with pytest.raises(ReglaDeNegocioError, match="junio y diciembre"):
        _previa(session).ejecutar(noviembre.id, unidad.id)


def test_excel_muestra_la_prima_y_apropiaciones_no_la_cuentan(session, contexto):
    unidad, antiguo, _, _, diciembre = contexto
    segunda = _periodo(session, date(2026, 12, 16), date(2026, 12, 31))
    primera = _liquidar(session).ejecutar(diciembre.id, unidad.id)
    sin_prima = _liquidar(session).ejecutar(segunda.id, unidad.id)
    tasas = RepositorioParametrosSQL(session).listar()
    from nomina.dominio.entidades.parametro_legal import ConjuntoParametros

    tasas_aprop = ConjuntoParametros(parametros=tuple(tasas)).tasas_apropiaciones(segunda.fecha_inicio)

    def _apropiaciones(liq):
        libro = load_workbook(BytesIO(exportar_liquidacion_excel(liq, primera, tasas_aprop)))
        hoja = libro["APROPIACIONES"]
        return [[c.value for c in fila] for fila in hoja.iter_rows(min_row=6, max_row=7)]

    antes = _apropiaciones(sin_prima)
    con_prima = _liquidar(session).ejecutar(
        segunda.id, unidad.id,
        {antiguo.id: EntradaPrima(dias_descontar=0, base_mensual=Decimal(2_000_000))},
    )
    assert _apropiaciones(con_prima) == antes

    libro = load_workbook(BytesIO(exportar_liquidacion_excel(con_prima)))
    resumen = libro["RESUMEN"]
    assert resumen.cell(row=5, column=10).value == "PRIMA DE SERVICIOS"
    hoja = libro["ANA ANTIGUA"]
    nombres = [hoja.cell(row=r, column=1).value for r in range(9, 30)]
    assert "PRIMA DE SERVICIOS (180 DÍAS)" in nombres


def test_api_previa_y_liquidar_con_prima(client, session, contexto):
    unidad, antiguo, _, _, diciembre = contexto
    r = client.get(f"/periodos/{diciembre.id}/prima/previa", params={"unidad_id": str(unidad.id)})
    assert r.status_code == 200, r.text
    fila = next(f for f in r.json() if f["empleado_id"] == str(antiguo.id))
    assert (fila["dias"], fila["base_mensual"], fila["valor"]) == (180, 2_000_000, 1_000_000)

    r = client.post(f"/periodos/{diciembre.id}/liquidar", json={
        "unidad_id": str(unidad.id),
        "prima": [{"empleado_id": str(antiguo.id), "dias_descontar": 0, "base_mensual": 2_000_000}],
    })
    assert r.status_code == 201, r.text
    emp = next(e for e in r.json()["empleados"] if e["empleado_id"] == str(antiguo.id))
    assert any(c["codigo"] == "prima_servicios" and c["valor"] == 1_000_000
               for c in emp["conceptos"])


def test_api_fecha_ingreso_se_guarda_y_se_borra(client, contexto):
    _, antiguo, _, _, _ = contexto
    r = client.patch(f"/empleados/{antiguo.id}", json={"fecha_ingreso": "2026-08-03"})
    assert r.json()["fecha_ingreso"] == "2026-08-03"
    r = client.patch(f"/empleados/{antiguo.id}", json={"cargo": "vigilante"})
    assert r.json()["fecha_ingreso"] == "2026-08-03"
    r = client.patch(f"/empleados/{antiguo.id}", json={"fecha_ingreso": None})
    assert r.json()["fecha_ingreso"] is None
