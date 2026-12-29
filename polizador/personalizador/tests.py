from io import StringIO
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from django.core.exceptions import ValidationError

from personalizador.licencias import (
    antiguedad_meses, balance_tipo, dias_licencia_ordinaria_correspondientes, dias_usados,
)
from personalizador.models import (
    Agente, CorteLicencia, GeneroAgente, LicenciaPermiso, PeriodoLicencia, PeriodoLicenciaAgente, TipoLicenciaPermiso,
)

UserModel = get_user_model()


class DiasLicenciaOrdinariaTest(TestCase):
    """Art. 8, Ley 645-A: tope de días corridos de licencia anual ordinaria según
    antigüedad acreditada al 31/12 de cada año."""

    def setUp(self):
        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")

    def _agente(self, fecha_ingreso):
        return Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez",
            sexo=self.genero, dni=30111222, cuil="20301112223",
            fecha_ingreso=fecha_ingreso,
        )

    def test_sin_antiguedad_no_tiene_licencia(self):
        agente = self._agente(date(2024, 7, 1))
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 0)

    def test_justo_en_6_meses(self):
        agente = self._agente(date(2024, 1, 1))
        self.assertEqual(antiguedad_meses(agente, date(2024, 7, 1)), 6)
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 23)

    def test_hasta_5_anios(self):
        agente = self._agente(date(2019, 12, 31))
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 23)

    def test_mas_de_5_hasta_10_anios(self):
        agente = self._agente(date(2019, 1, 1))
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 28)

    def test_mas_de_10_hasta_18_anios(self):
        agente = self._agente(date(2010, 1, 1))
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 42)

    def test_mas_de_18_anios(self):
        agente = self._agente(date(2000, 1, 1))
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 49)

    def test_aportes_reconocidos_suman_al_cupo(self):
        # Ingreso 2019 (5 años al 31/12/2024 -> 23 días) + 5 años y 12 meses de aportes
        # (30 días = 1 mes) -> 11 años -> 42 días.
        agente = self._agente(date(2019, 12, 31))
        agente.instrumentos_legales.create(concepto="aportes_anses", anios=5, meses=11, dias=30)
        self.assertEqual(antiguedad_meses(agente, date(2024, 12, 31)), 11 * 12)
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 42)

    def test_aportes_no_cuentan_sin_fecha_ingreso(self):
        agente = self._agente(None)
        agente.instrumentos_legales.create(concepto="aportes_anses", anios=20)
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 0)

    def test_sin_fecha_ingreso(self):
        agente = self._agente(None)
        self.assertEqual(dias_licencia_ordinaria_correspondientes(agente, 2024), 0)


class BalanceTipoTest(TestCase):
    """balance_tipo no debe computar los registros anulados."""

    def setUp(self):
        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.agente = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez",
            sexo=genero, dni=30222333, cuil="27302223334",
            fecha_ingreso=date(2000, 1, 1),
        )
        self.tipo_anual = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        self.tipo_fijo = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="PER", tipolicenciapermiso_nombre="Donación de Sangre",
            tipolicenciapermiso_unidad="DH", tipolicenciapermiso_tope_cantidad=1,
            tipolicenciapermiso_tope_periodo="VEZ",
        )
        PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2024,
            periodolicencia_apertura=date(2024, 12, 15), periodolicencia_fecha_limite_solicitud=date(2025, 3, 31),
        )

    def _licencia(self, tipo, cantidad, anulada=False, fecha_desde=date(2024, 3, 1)):
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=tipo,
            licenciapermiso_fecha_desde=fecha_desde, licenciapermiso_cantidad=cantidad,
            licenciapermiso_anulada=anulada,
        )
        licencia.full_clean()
        licencia.save()
        return licencia

    def test_licencia_anual_usa_antiguedad(self):
        self._licencia(self.tipo_anual, 10, fecha_desde=date(2024, 12, 20))
        balance = balance_tipo(self.agente, self.tipo_anual, 2024)
        self.assertEqual(balance["correspondientes"], 49)
        self.assertEqual(balance["usados"], 10)
        self.assertEqual(balance["disponibles"], 39)

    def test_registro_anulado_no_descuenta(self):
        self._licencia(self.tipo_anual, 10, anulada=True, fecha_desde=date(2024, 12, 20))
        balance = balance_tipo(self.agente, self.tipo_anual, 2024)
        self.assertEqual(balance["usados"], 0)
        self.assertEqual(balance["disponibles"], 49)

    def test_tipo_con_tope_fijo_por_evento_sin_correspondientes(self):
        self._licencia(self.tipo_fijo, 1)
        balance = balance_tipo(self.agente, self.tipo_fijo, 2024)
        # tope_periodo="VEZ" (no "ANI"): no hay un correspondiente anual fijo
        self.assertIsNone(balance["correspondientes"])
        self.assertIsNone(balance["disponibles"])
        self.assertEqual(balance["usados"], 1)


class CorteLicenciaTest(TestCase):
    """Corte de una Licencia Anual: los días gozados antes del reintegro y el saldo
    pendiente cuentan para el balance del período de la licencia (el saldo queda
    reservado en el corte, no vuelve al pozo), y las fracciones que lo consumen no
    vuelven a descontar del cupo anual."""

    def setUp(self):
        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.agente = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez",
            sexo=genero, dni=30222333, cuil="27302223334",
            fecha_ingreso=date(2000, 1, 1),
        )
        self.tipo_anual = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2024,
            periodolicencia_apertura=date(2024, 12, 15), periodolicencia_fecha_limite_solicitud=date(2025, 3, 31),
        )
        PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2025,
            periodolicencia_apertura=date(2025, 12, 15), periodolicencia_fecha_limite_solicitud=date(2026, 3, 31),
        )
        self.licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2024, 12, 20), licenciapermiso_cantidad=21,
        )
        self.licencia.full_clean()
        self.licencia.save()

    def _corte(self, dias_gozados=10, dias_pendientes=11, fecha_reintegro=date(2024, 12, 30)):
        return CorteLicencia.objects.create(
            cortelicencia_licencia=self.licencia,
            cortelicencia_fecha_reintegro=fecha_reintegro,
            cortelicencia_dias_gozados=dias_gozados,
            cortelicencia_dias_pendientes=dias_pendientes,
            cortelicencia_fecha_vencimiento=date(2025, 4, 30),
        )

    def test_dias_usados_cuenta_gozados_mas_saldo_pendiente(self):
        self._corte()
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2024), 21)

    def test_dias_no_reservados_por_el_corte_vuelven_al_periodo(self):
        self._corte(dias_gozados=10, dias_pendientes=5)
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2024), 15)

    def test_dias_restantes_baja_al_cargar_una_fraccion(self):
        corte = self._corte()
        LicenciaPermiso.objects.create(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2025, 2, 1), licenciapermiso_cantidad=3,
            licenciapermiso_saldo_de_corte=corte,
        )
        self.assertEqual(corte.dias_restantes, 8)

    def test_fraccion_no_descuenta_del_cupo_anual_del_ano_en_que_se_usa(self):
        corte = self._corte()
        LicenciaPermiso.objects.create(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2025, 2, 1), licenciapermiso_cantidad=3,
            licenciapermiso_saldo_de_corte=corte,
        )
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2024), 21)

    def test_saldo_usado_no_vuelve_a_quedar_disponible(self):
        """El saldo de un corte ya usado como fracción no aparece de nuevo como
        disponible del período (antes se contaba dos veces)."""
        corte = self._corte()
        LicenciaPermiso.objects.create(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2025, 2, 1), licenciapermiso_cantidad=11,
            licenciapermiso_saldo_de_corte=corte,
        )
        balance = balance_tipo(self.agente, self.tipo_anual, 2024)
        self.assertEqual(balance["disponibles"], balance["correspondientes"] - 21)
        self.assertEqual(corte.dias_restantes, 0)

    def test_fraccion_puede_cruzar_al_ano_calendario_siguiente(self):
        corte = self._corte()
        fraccion = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2025, 2, 1), licenciapermiso_cantidad=5,
            licenciapermiso_saldo_de_corte=corte,
        )
        fraccion.full_clean()
        fraccion.save()
        self.assertEqual(corte.dias_restantes, 6)
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2025), 0)

    def test_fraccion_no_puede_superar_el_saldo_pendiente(self):
        corte = self._corte()
        fraccion = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2025, 2, 1), licenciapermiso_cantidad=12,
            licenciapermiso_saldo_de_corte=corte,
        )
        with self.assertRaises(ValidationError):
            fraccion.full_clean()

    def test_fraccion_no_puede_superar_fecha_de_vencimiento(self):
        corte = self._corte()
        fraccion = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2025, 5, 1), licenciapermiso_cantidad=3,
            licenciapermiso_saldo_de_corte=corte,
        )
        with self.assertRaises(ValidationError):
            fraccion.full_clean()

    def test_vencimiento_sugerido_es_el_dia_anterior_al_periodo_siguiente(self):
        from personalizador.licencias import vencimiento_saldo_corte
        # Licencia del periodo 2024: vence el día anterior a la apertura del 2025.
        self.assertEqual(vencimiento_saldo_corte(self.licencia), date(2025, 12, 14))

        periodo_2025 = PeriodoLicencia.objects.get(periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2025)
        periodo_2025.periodolicencia_apertura = date(2025, 12, 18)
        periodo_2025.save()
        self.assertEqual(vencimiento_saldo_corte(self.licencia), date(2025, 12, 17))

    def test_form_de_corte_sugiere_el_vencimiento(self):
        usuario = UserModel.objects.create_superuser("rrhh", "rrhh@example.com", "x")
        self.client.force_login(usuario)
        respuesta = self.client.get(reverse("personalizador:crear-cortelicencia", args=[self.licencia.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["form"].initial["cortelicencia_fecha_vencimiento"], date(2025, 12, 14))

    def test_corte_no_permitido_sobre_licencia_no_anual(self):
        tipo_otro = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="PER", tipolicenciapermiso_nombre="Donación de Sangre",
            tipolicenciapermiso_unidad="DH", tipolicenciapermiso_tope_cantidad=1,
            tipolicenciapermiso_tope_periodo="VEZ",
        )
        licencia_otro = LicenciaPermiso.objects.create(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=tipo_otro,
            licenciapermiso_fecha_desde=date(2024, 1, 5), licenciapermiso_cantidad=1,
        )
        corte = CorteLicencia(
            cortelicencia_licencia=licencia_otro,
            cortelicencia_fecha_reintegro=date(2024, 1, 5),
            cortelicencia_dias_gozados=0, cortelicencia_dias_pendientes=1,
            cortelicencia_fecha_vencimiento=date(2025, 4, 30),
        )
        with self.assertRaises(ValidationError):
            corte.full_clean()


class LicenciaAnualAdelantadaTest(TestCase):
    """Art. 10, Ley 645-A: la Licencia Anual Ordinaria puede adelantarse, total o
    parcialmente, contra el cupo del PROPIO período de fecha_desde (año vencido: el
    período <año> recién abre el 15/12/<año>, así que tomarlo antes es "adelantarlo"),
    no contra el año siguiente."""

    def setUp(self):
        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.agente = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez",
            sexo=genero, dni=30222333, cuil="27302223334",
            fecha_ingreso=date(2000, 1, 1),  # +18 años -> 49 días/año
        )
        self.tipo_anual = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        self.tipo_adelantada = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual Proporcional",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        self.periodo_2024 = PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2024,
            periodolicencia_apertura=date(2024, 12, 15), periodolicencia_fecha_limite_solicitud=date(2025, 3, 31),
        )
        self.periodo_2025 = PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2025,
            periodolicencia_apertura=date(2025, 12, 15), periodolicencia_fecha_limite_solicitud=date(2026, 3, 31),
        )

    def _guardar(self, tipo, fecha_desde, cantidad):
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=tipo,
            licenciapermiso_fecha_desde=fecha_desde, licenciapermiso_cantidad=cantidad,
        )
        licencia.full_clean()
        licencia.save()
        return licencia

    def test_balance_adelantada_sin_uso_muestra_cupo_del_propio_periodo(self):
        balance = balance_tipo(self.agente, self.tipo_adelantada, 2025)
        self.assertEqual(balance["correspondientes"], 49)
        self.assertEqual(balance["usados"], 0)
        self.assertEqual(balance["disponibles"], 49)

    def test_adelanto_consume_cupo_del_propio_periodo(self):
        self._guardar(self.tipo_adelantada, date(2025, 8, 18), 10)
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2024), 0)
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2025), 10)

        balance_2025 = balance_tipo(self.agente, self.tipo_anual, 2025)
        self.assertEqual(balance_2025["correspondientes"], 49)
        self.assertEqual(balance_2025["disponibles"], 39)

    def test_adelanto_no_puede_superar_cupo_disponible(self):
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_adelantada,
            licenciapermiso_fecha_desde=date(2025, 8, 18), licenciapermiso_cantidad=50,
        )
        with self.assertRaises(ValidationError):
            licencia.full_clean()

    def test_adelanto_descuenta_cupo_ya_comprometido_por_licencia_anual_normal(self):
        self._guardar(self.tipo_anual, date(2026, 1, 10), 40)
        balance = balance_tipo(self.agente, self.tipo_adelantada, 2025)
        self.assertEqual(balance["correspondientes"], 9)

    def test_editar_adelanto_no_se_descuenta_dos_veces_contra_si_mismo(self):
        licencia = self._guardar(self.tipo_adelantada, date(2025, 8, 18), 20)
        licencia.licenciapermiso_cantidad = 25
        licencia.full_clean()
        licencia.save()
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2025), 25)

    def test_periodo_compartido_entre_anual_y_art10(self):
        """Art. 7 y Art. 10 comparten el mismo PeriodoLicencia LOR_ANUAL de un año
        dado: Art. 10 no tiene cupo propio, adelanta días del mismo pozo de Art. 7."""
        anual = self._guardar(self.tipo_anual, date(2026, 1, 10), 20)
        adelanto = self._guardar(self.tipo_adelantada, date(2025, 8, 18), 10)

        self.assertEqual(anual.licenciapermiso_periodo, self.periodo_2025)
        self.assertEqual(adelanto.licenciapermiso_periodo, self.periodo_2025)
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2025), 30)

    def test_congelado_no_cambia_si_se_corrige_fecha_ingreso_despues(self):
        """El cupo por antigüedad se congela (PeriodoLicenciaAgente) la primera vez
        que se usa un período: una corrección posterior de fecha_ingreso no debe
        alterar retroactivamente el balance ya otorgado."""
        self._guardar(self.tipo_anual, date(2025, 3, 1), 10)
        self.assertEqual(balance_tipo(self.agente, self.tipo_anual, 2024)["correspondientes"], 49)

        self.agente.fecha_ingreso = date(2023, 1, 1)  # antigüedad << 5 años -> otro tramo (23 días)
        self.agente.save()

        self.assertEqual(balance_tipo(self.agente, self.tipo_anual, 2024)["correspondientes"], 49)

    def test_adelanto_sin_fecha_ingreso_explica_el_motivo_y_no_congela_cupo(self):
        self.agente.fecha_ingreso = None
        self.agente.save()
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_adelantada,
            licenciapermiso_fecha_desde=date(2025, 8, 18), licenciapermiso_cantidad=5,
        )
        with self.assertRaises(ValidationError) as ctx:
            licencia.full_clean()
        self.assertIn("fecha de ingreso", str(ctx.exception))
        self.assertFalse(PeriodoLicenciaAgente.objects.filter(periodolicenciaagente_agente=self.agente).exists())

        self.agente.fecha_ingreso = date(2000, 1, 1)
        self.agente.save()
        self._guardar(self.tipo_adelantada, date(2025, 8, 18), 5)
        self.assertEqual(balance_tipo(self.agente, self.tipo_adelantada, 2025)["disponibles"], 44)

    def test_clean_falla_si_no_existe_periodo(self):
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2030, 1, 10), licenciapermiso_cantidad=10,
        )
        with self.assertRaises(ValidationError):
            licencia.full_clean()

    def test_anual_va_al_periodo_ya_abierto_a_su_fecha(self):
        """Año vencido: la Anual 2025 abre el 15/12/2025 y se goza mayormente en 2026,
        sin dejar de ser del período 2025."""
        antes_de_abrir_2025 = self._guardar(self.tipo_anual, date(2025, 3, 10), 5)
        apertura_2025 = self._guardar(self.tipo_anual, date(2025, 12, 15), 5)
        gozada_en_2026 = self._guardar(self.tipo_anual, date(2026, 3, 10), 5)

        self.assertEqual(antes_de_abrir_2025.licenciapermiso_periodo, self.periodo_2024)
        self.assertEqual(apertura_2025.licenciapermiso_periodo, self.periodo_2025)
        self.assertEqual(gozada_en_2026.licenciapermiso_periodo, self.periodo_2025)
        self.assertEqual(dias_usados(self.agente, self.tipo_anual, 2025), 10)

    def test_anual_respeta_la_apertura_cargada_en_el_periodo(self):
        periodo_2023 = PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2023,
            periodolicencia_apertura=date(2023, 12, 15), periodolicencia_fecha_limite_solicitud=date(2024, 3, 31),
        )
        self.periodo_2024.periodolicencia_apertura = date(2024, 12, 20)
        self.periodo_2024.save()
        self.assertEqual(self._guardar(self.tipo_anual, date(2024, 12, 18), 5).licenciapermiso_periodo, periodo_2023)
        self.assertEqual(self._guardar(self.tipo_anual, date(2024, 12, 20), 5).licenciapermiso_periodo, self.periodo_2024)

    def test_adelanto_va_al_periodo_de_su_propio_anio(self):
        adelanto = self._guardar(self.tipo_adelantada, date(2025, 3, 10), 5)
        self.assertEqual(adelanto.licenciapermiso_periodo, self.periodo_2025)


class AdelantoBloqueadoPorSaldoPendienteTest(TestCase):
    """No se puede tomar un adelanto de Art. 10 contra el período P (el propio año
    de fecha_desde) mientras quede saldo pendiente sin resolver de un corte de un
    período LOR_ANUAL anterior (estrictamente) a P."""

    def setUp(self):
        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.agente = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez",
            sexo=genero, dni=30222333, cuil="27302223334",
            fecha_ingreso=date(2000, 1, 1),  # +18 años -> 49 días/año
        )
        self.tipo_anual = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        self.tipo_adelantada = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual Proporcional",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        for anio in (2023, 2024, 2025):
            PeriodoLicencia.objects.create(
                periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=anio,
                periodolicencia_apertura=date(anio, 12, 15), periodolicencia_fecha_limite_solicitud=date(anio + 1, 3, 31),
            )

    def _licencia_con_corte(self, fecha_desde, cantidad, dias_gozados, dias_pendientes):
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=fecha_desde, licenciapermiso_cantidad=cantidad,
        )
        licencia.full_clean()
        licencia.save()
        CorteLicencia.objects.create(
            cortelicencia_licencia=licencia,
            cortelicencia_fecha_reintegro=fecha_desde,
            cortelicencia_dias_gozados=dias_gozados,
            cortelicencia_dias_pendientes=dias_pendientes,
            cortelicencia_fecha_vencimiento=date(fecha_desde.year + 2, 4, 30),
        )
        return licencia

    def test_art10_bloqueado_por_saldo_de_corte_pendiente_de_periodo_anterior(self):
        self._licencia_con_corte(date(2024, 1, 10), 42, dias_gozados=10, dias_pendientes=32)  # periodo 2023

        adelanto = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_adelantada,
            licenciapermiso_fecha_desde=date(2024, 3, 1), licenciapermiso_cantidad=5,
        )
        with self.assertRaises(ValidationError):
            adelanto.full_clean()

    def test_art10_permitido_si_corte_pendiente_es_del_mismo_periodo_destino(self):
        """Un saldo pendiente del propio período que se está adelantando (P, no
        anterior a P) no bloquea el adelanto."""
        self._licencia_con_corte(date(2024, 12, 20), 42, dias_gozados=10, dias_pendientes=32)  # periodo 2024

        adelanto = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_adelantada,
            licenciapermiso_fecha_desde=date(2024, 8, 1), licenciapermiso_cantidad=5,
        )
        adelanto.full_clean()  # no debe levantar ValidationError
        adelanto.save()


class CupoLicenciaAnualTest(TestCase):
    """Art. 7: una Licencia Anual no puede superar lo que queda del cupo de su
    período, que comparte con los adelantos del Art. 10."""

    def setUp(self):
        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.agente = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez",
            sexo=genero, dni=30222333, cuil="27302223334",
            fecha_ingreso=date(2019, 9, 1),  # 7 años al 31/12/2026 -> 28 días
        )
        self.tipo_anual = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        self.tipo_adelantada = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual Proporcional",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        for anio in (2026, 2027):
            PeriodoLicencia.objects.create(
                periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=anio,
                periodolicencia_apertura=date(anio, 12, 15), periodolicencia_fecha_limite_solicitud=date(anio + 1, 3, 31),
            )

    def _licencia(self, tipo, fecha_desde, cantidad, **extra):
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=tipo,
            licenciapermiso_fecha_desde=fecha_desde, licenciapermiso_cantidad=cantidad, **extra,
        )
        licencia.full_clean()
        licencia.save()
        return licencia

    def test_anual_dentro_del_cupo(self):
        self._licencia(self.tipo_anual, date(2027, 1, 4), 28)

    def test_anual_que_supera_el_cupo_es_rechazada(self):
        with self.assertRaises(ValidationError):
            self._licencia(self.tipo_anual, date(2027, 1, 4), 29)

    def test_anual_descuenta_el_adelanto_del_mismo_periodo(self):
        self._licencia(self.tipo_adelantada, date(2026, 10, 13), 2)
        with self.assertRaises(ValidationError):
            self._licencia(self.tipo_anual, date(2027, 1, 4), 28)
        self._licencia(self.tipo_anual, date(2027, 1, 4), 26)

    def test_editar_una_anual_no_cuenta_dos_veces_sus_propios_dias(self):
        licencia = self._licencia(self.tipo_anual, date(2027, 1, 4), 20)
        licencia.licenciapermiso_cantidad = 28
        licencia.full_clean()

    def test_corte_y_fraccion_agotan_el_cupo(self):
        """Caso real: adelanto de 2, Anual de 26 cortada (21 gozados + 5 pendientes),
        fracción de 5 con el saldo: no queda nada disponible."""
        self._licencia(self.tipo_adelantada, date(2026, 10, 13), 2)
        licencia = self._licencia(self.tipo_anual, date(2027, 1, 4), 26)
        corte = CorteLicencia.objects.create(
            cortelicencia_licencia=licencia, cortelicencia_fecha_reintegro=date(2027, 1, 24),
            cortelicencia_dias_gozados=21, cortelicencia_dias_pendientes=5,
            cortelicencia_fecha_vencimiento=date(2027, 12, 14),
        )
        self._licencia(self.tipo_anual, date(2027, 3, 27), 5, licenciapermiso_saldo_de_corte=corte)
        balance = balance_tipo(self.agente, self.tipo_anual, 2026)
        self.assertEqual((balance["correspondientes"], balance["usados"], balance["disponibles"]), (28, 28, 0))
        with self.assertRaises(ValidationError):
            self._licencia(self.tipo_anual, date(2027, 2, 15), 1)


class RecalcularCupoTest(TestCase):
    """Boton "Recalcular cupo" del control de licencias del agente."""

    def setUp(self):
        self.periodo, _ = PeriodoLicencia.objects.get_or_create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2025,
            defaults={"periodolicencia_apertura": date(2025, 12, 15), "periodolicencia_fecha_limite_solicitud": date(2026, 3, 31)},
        )
        sexo, _ = GeneroAgente.objects.get_or_create(generoagente_nombre="Masculino")
        # 6 años al 31/12/2025 (28 dias) + 8 años de aportes = 14 años (42 dias).
        self.agente = Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez", sexo=sexo, dni=30111222,
            cuil="20-30111222-0", fecha_ingreso=date(2019, 9, 1),
        )
        self.agente.instrumentos_legales.create(concepto="aportes_anses", anios=8)
        self.snapshot = PeriodoLicenciaAgente.objects.create(
            periodolicenciaagente_agente=self.agente, periodolicenciaagente_periodo=self.periodo,
            periodolicenciaagente_dias_correspondientes=28,
        )
        self.usuario = UserModel.objects.create_user("rrhh", password="x")
        self.usuario.user_permissions.set(Permission.objects.filter(
            content_type__app_label="personalizador",
            codename__in=["view_licenciapermiso", "change_periodolicenciaagente"],
        ))
        self.client.force_login(self.usuario)
        self.control = reverse("personalizador:control-licencias-agente", args=[self.agente.pk]) + "?anio=2025"
        self.url = reverse("personalizador:recalcular-cupo-agente", args=[self.agente.pk, 2025])

    def _dias(self):
        self.snapshot.refresh_from_db()
        return self.snapshot.periodolicenciaagente_dias_correspondientes

    def test_muestra_valores_sin_modificar(self):
        self.assertContains(self.client.get(self.control), self.url)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'name="guardado" value="28"')
        self.assertContains(respuesta, 'name="calculado" value="42"')
        self.assertContains(respuesta, "14 años y 3 meses")
        self.assertEqual(self._dias(), 28)

    def test_confirmar_actualiza_y_deja_historial(self):
        respuesta = self.client.post(self.url, {"guardado": "28", "calculado": "42"})
        self.assertRedirects(respuesta, self.control)
        self.assertEqual(self._dias(), 42)
        historial = self.snapshot.periodolicenciaagente_history.latest()
        self.assertEqual(historial.history_user, self.usuario)
        self.assertEqual(historial.prev_record.periodolicenciaagente_dias_correspondientes, 28)
        self.assertNotContains(self.client.get(self.control), "Recalcular cupo")

    def test_solo_cambia_el_periodo_elegido(self):
        periodo_2024, _ = PeriodoLicencia.objects.get_or_create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2024,
            defaults={"periodolicencia_apertura": date(2024, 12, 15), "periodolicencia_fecha_limite_solicitud": date(2025, 3, 31)},
        )
        otro = PeriodoLicenciaAgente.objects.create(
            periodolicenciaagente_agente=self.agente, periodolicenciaagente_periodo=periodo_2024,
            periodolicenciaagente_dias_correspondientes=28,
        )
        self.client.post(self.url, {"guardado": "28", "calculado": "42"})
        otro.refresh_from_db()
        self.assertEqual(otro.periodolicenciaagente_dias_correspondientes, 28)

    def test_valor_confirmado_viejo_no_se_aplica(self):
        """Si el legajo cambio despues de abrir la pagina, hay que confirmar de nuevo."""
        self.agente.instrumentos_legales.create(concepto="aportes_ley", anios=10)
        respuesta = self.client.post(self.url, {"guardado": "28", "calculado": "42"})
        self.assertRedirects(respuesta, self.url)
        self.assertEqual(self._dias(), 28)

    def test_sin_fecha_de_ingreso_no_pisa_el_cupo(self):
        Agente.objects.filter(pk=self.agente.pk).update(fecha_ingreso=None)
        self.assertNotContains(self.client.get(self.control), "Recalcular cupo")
        respuesta = self.client.post(self.url, {"guardado": "28", "calculado": "0"}, follow=True)
        self.assertContains(respuesta, "no tiene cargada la fecha de ingreso")
        self.assertEqual(self._dias(), 28)

    def test_sin_cupo_guardado(self):
        self.snapshot.delete()
        self.assertNotContains(self.client.get(self.control), "Recalcular cupo")
        self.assertRedirects(self.client.post(self.url), self.control)
        self.assertFalse(PeriodoLicenciaAgente.objects.filter(periodolicenciaagente_agente=self.agente).exists())

    def test_requiere_permiso(self):
        self.usuario.user_permissions.remove(Permission.objects.get(codename="change_periodolicenciaagente"))
        self.assertNotContains(self.client.get(self.control), "Recalcular cupo")
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"guardado": "28", "calculado": "42"}).status_code, 403)
        self.assertEqual(self._dias(), 28)

    def _otro_agente(self, dni, **kwargs):
        agente = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos=f"Agente{dni}", sexo=self.agente.sexo, dni=dni,
            cuil="20-30111222-0", **kwargs)
        PeriodoLicenciaAgente.objects.create(
            periodolicenciaagente_agente=agente, periodolicenciaagente_periodo=self.periodo,
            periodolicenciaagente_dias_correspondientes=28,
        )
        return agente

    def test_listado_muestra_solo_desactualizados(self):
        self._otro_agente(30111223, fecha_ingreso=date(2019, 9, 1))  # 28 dias: al dia.
        self._otro_agente(30111224)  # Sin fecha de ingreso.
        respuesta = self.client.get(reverse("personalizador:lista-cupos-desactualizados"))
        self.assertEqual(
            [(f["agente"], f["anio"], f["guardado"], f["calculado"]) for f in respuesta.context["filas"]],
            [(self.agente, 2025, 28, 42)],
        )
        self.assertContains(respuesta, f"{self.url}?origen=listado")

    def test_listado_filtra_por_anio(self):
        url = reverse("personalizador:lista-cupos-desactualizados")
        self.assertEqual(len(self.client.get(url, {"anio": "2025"}).context["filas"]), 1)
        self.assertContains(self.client.get(url, {"anio": "2024"}), "No hay cupos desactualizados en el período 2024")
        self.assertEqual(len(self.client.get(url, {"anio": "x"}).context["filas"]), 1)

    def test_listado_no_suma_consultas_por_agente(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from personalizador.licencias import cupos_desactualizados
        with CaptureQueriesContext(connection) as uno:
            self.assertEqual(len(cupos_desactualizados()), 1)
        for dni in (30111225, 30111226, 30111227):
            self._otro_agente(dni, fecha_ingreso=date(2000, 1, 1))
        with CaptureQueriesContext(connection) as varios:
            self.assertEqual(len(cupos_desactualizados()), 4)
        self.assertEqual(len(uno), len(varios))

    def test_confirmar_desde_el_listado_vuelve_al_listado(self):
        listado = reverse("personalizador:lista-cupos-desactualizados")
        datos = {"guardado": "28", "calculado": "42"}
        # Si los valores cambiaron, se vuelve a confirmar sin perder el origen.
        respuesta = self.client.post(f"{self.url}?origen=listado-anio", {**datos, "calculado": "49"})
        self.assertRedirects(respuesta, f"{self.url}?origen=listado-anio")
        respuesta = self.client.post(f"{self.url}?origen=listado-anio", datos)
        self.assertRedirects(respuesta, f"{listado}?anio=2025")
        self.assertEqual(self._dias(), 42)
        self.assertEqual(self.client.get(listado).context["filas"], [])

    def test_listado_requiere_permiso_y_esta_en_el_navbar(self):
        url = reverse("personalizador:lista-cupos-desactualizados")
        # El menu RRHH completo depende de add_agente.
        self.usuario.user_permissions.add(Permission.objects.get(codename="add_agente"))
        self.assertContains(self.client.get(self.control), f'href="{url}"')
        self.usuario.user_permissions.remove(Permission.objects.get(codename="change_periodolicenciaagente"))
        self.assertNotContains(self.client.get(self.control), f'href="{url}"')
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_anios_sin_separador_de_miles(self):
        """USE_THOUSAND_SEPARATOR formatea los enteros: un "2.025" en el selector o en un
        link no se puede leer como año y la vista caia en el año actual."""
        listado = reverse("personalizador:lista-cupos-desactualizados")
        control = self.client.get(self.control)
        self.assertContains(control, '<option value="2025" selected>2025</option>', html=True)
        self.assertContains(self.client.get(listado), 'href="?anio=2025"')
        for respuesta in (control, self.client.get(listado), self.client.get(self.url)):
            self.assertNotContains(respuesta, "2.025")

    def test_cero_no_se_muestra_como_sin_tope(self):
        """0 dias se muestra como "0"; el "—" queda solo para los tipos sin tope."""
        import re
        self.snapshot.delete()
        Agente.objects.filter(pk=self.agente.pk).update(fecha_ingreso=None)
        TipoLicenciaPermiso.objects.get_or_create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual")
        TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Prueba sin tope")
        self.client.force_login(UserModel.objects.create_superuser("admin", "admin@example.com", "x"))
        for url in (self.control, reverse("personalizador:ficha-agente", args=[self.agente.pk])):
            html = self.client.get(url).content.decode()
            filas = {}
            for fila in re.findall(r"<tr>(.*?)</tr>", html, re.S):
                celdas = [c.strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S)]
                if celdas:
                    filas[celdas[0]] = celdas[-3:]
            self.assertEqual(filas["Anual"], ["0", "0", "0"], url)
            self.assertEqual(filas["Prueba sin tope"], ["—", "0", "—"], url)


class LicenciaInviernoTest(TestCase):
    """Anual de Invierno usa su propia categoría de PeriodoLicencia (turnos fijos
    por decreto) y no participa del congelado de cupo por antigüedad."""

    def setUp(self):
        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.agente = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez",
            sexo=genero, dni=30222333, cuil="27302223334",
            fecha_ingreso=date(2000, 1, 1),
        )
        self.tipo_invierno = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual de Invierno",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        self.periodo_invierno_2025 = PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_INVIERNO", periodolicencia_anio=2025,
            periodolicencia_turno1_desde=date(2025, 7, 16), periodolicencia_turno1_hasta=date(2025, 7, 25),
            periodolicencia_turno2_desde=date(2025, 7, 28), periodolicencia_turno2_hasta=date(2025, 8, 6),
        )

    def test_invierno_no_genera_periodolicenciaagente(self):
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=self.tipo_invierno,
            licenciapermiso_fecha_desde=date(2025, 7, 16), licenciapermiso_cantidad=10,
        )
        licencia.full_clean()
        licencia.save()

        self.assertEqual(licencia.licenciapermiso_periodo, self.periodo_invierno_2025)
        self.assertFalse(PeriodoLicenciaAgente.objects.filter(periodolicenciaagente_agente=self.agente).exists())


class PeriodoLicenciaModelTest(TestCase):
    """PeriodoLicencia.clean() exige los campos según categoría (Ley 645-A: fechas
    reales de decreto, no inventadas por el sistema)."""

    def test_anual_requiere_apertura_y_limite(self):
        periodo = PeriodoLicencia(periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2030)
        with self.assertRaises(ValidationError):
            periodo.full_clean()

    def test_invierno_requiere_los_4_campos_de_turno(self):
        periodo = PeriodoLicencia(
            periodolicencia_categoria="LOR_INVIERNO", periodolicencia_anio=2030,
            periodolicencia_turno1_desde=date(2030, 7, 16), periodolicencia_turno1_hasta=date(2030, 7, 25),
        )
        with self.assertRaises(ValidationError):
            periodo.full_clean()

    def test_invierno_turno2_debe_empezar_despues_del_turno1(self):
        periodo = PeriodoLicencia(
            periodolicencia_categoria="LOR_INVIERNO", periodolicencia_anio=2030,
            periodolicencia_turno1_desde=date(2030, 7, 16), periodolicencia_turno1_hasta=date(2030, 7, 25),
            periodolicencia_turno2_desde=date(2030, 7, 20), periodolicencia_turno2_hasta=date(2030, 8, 6),
        )
        with self.assertRaises(ValidationError):
            periodo.full_clean()


class LicenciaPermisoViewsPermissionTest(TestCase):
    """Las vistas de licencias exigen los permisos correspondientes: sin login
    redirigen, y las funciones basadas en @permission_required(raise_exception=True)
    devuelven 403 a un usuario logueado sin el permiso."""

    def setUp(self):
        self.user = UserModel.objects.create_user(username="licencias_user", password="pass1234!")

    def test_crear_licencia_requiere_login(self):
        resp = self.client.get(reverse("personalizador:crear-licenciapermiso"))
        self.assertEqual(resp.status_code, 302)

    def test_lista_licenciapermisos_403_sin_permiso(self):
        self.client.login(username="licencias_user", password="pass1234!")
        resp = self.client.get(reverse("personalizador:lista-licenciapermisos"))
        self.assertEqual(resp.status_code, 403)

    def test_lista_licenciapermisos_ok_con_permiso(self):
        perm = Permission.objects.get(codename="view_licenciapermiso", content_type__app_label="personalizador")
        self.user.user_permissions.add(perm)
        self.client.login(username="licencias_user", password="pass1234!")
        resp = self.client.get(reverse("personalizador:lista-licenciapermisos"))
        self.assertEqual(resp.status_code, 200)

    def test_crear_licenciapermiso_ok_con_permiso(self):
        """El formulario (con el cálculo automático de días vía la API de balance)
        debe renderizar sin errores de template."""
        perm = Permission.objects.get(codename="add_licenciapermiso", content_type__app_label="personalizador")
        self.user.user_permissions.add(perm)
        self.client.login(username="licencias_user", password="pass1234!")
        resp = self.client.get(reverse("personalizador:crear-licenciapermiso"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "licenciapermiso-balance/")


class InstrumentosAgenteTest(TestCase):
    """Vinculacion de los instrumentos legales del Agente (personalizador/instrumentos.py)."""

    def setUp(self):
        from secretariador.models import InstrumentosLegalesDecretos, InstrumentosLegalesResoluciones
        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.res_presidencia = InstrumentosLegalesResoluciones.objects.create(
            instrumentolegalresoluciones_tipo="P", instrumentolegalresoluciones_numero=38,
            instrumentolegalresoluciones_ano="2021",
        )
        self.res_directorio = InstrumentosLegalesResoluciones.objects.create(
            instrumentolegalresoluciones_tipo="D", instrumentolegalresoluciones_numero=940,
            instrumentolegalresoluciones_acta="32", instrumentolegalresoluciones_ano="2015",
        )
        self.decreto = InstrumentosLegalesDecretos.objects.create(
            instrumentolegaldecretos_tipo="P", instrumentolegaldecretos_numero=1458,
            instrumentolegaldecretos_ano="2012",
        )

    def _agente(self, **kwargs):
        return Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez", sexo=self.genero,
            dni=30111222, cuil="20301112223", **kwargs,
        )

    def test_parsear(self):
        from personalizador.instrumentos import parsear
        self.assertEqual(parsear("940/32/2015"), (940, "32", "2015"))
        self.assertEqual(parsear("0038-21"), (38, None, "2021"))
        self.assertEqual(parsear("2760/97"), (2760, None, "1997"))
        self.assertIsNone(parsear("1570"))
        self.assertIsNone(parsear("RES. ANSES 26"))

    def test_buscar_por_tipo(self):
        from personalizador.instrumentos import buscar, AMBIGUO, SIN_MATCH, RES, DEC
        self.assertEqual(buscar(RES, "0038/21").instrumento, self.res_presidencia)
        self.assertEqual(buscar(RES, "940/32/2015").instrumento, self.res_directorio)
        self.assertEqual(buscar(RES, "940/2015").motivo, SIN_MATCH)
        self.assertEqual(buscar(DEC, "1458/12").instrumento, self.decreto)
        self.assertEqual(buscar(None, "1458/2012").tipo, DEC)
        self.assertEqual(buscar("DIS", "1458/2012").motivo, SIN_MATCH)

        from secretariador.models import InstrumentosLegalesDecretos
        InstrumentosLegalesDecretos.objects.create(
            instrumentolegaldecretos_tipo="P", instrumentolegaldecretos_numero=38,
            instrumentolegaldecretos_ano="2021",
        )
        self.assertEqual(buscar(None, "38/2021").motivo, AMBIGUO)

    def test_clean_rechaza_dos_instrumentos_en_una_fila_y_tipo_no_admitido(self):
        from personalizador.models import AgenteInstrumento
        agente = self._agente()
        fila = AgenteInstrumento(agente=agente, concepto="bonificacion", resolucion=self.res_presidencia, decreto=self.decreto)
        with self.assertRaises(ValidationError):
            fila.clean()
        fila = AgenteInstrumento(agente=agente, concepto="pase_planta", resolucion=self.res_presidencia)
        with self.assertRaises(ValidationError):
            fila.clean()
        # Aportes: sin instrumento vale si reconoce tiempo; los demas conceptos necesitan instrumento.
        AgenteInstrumento(agente=agente, concepto="aportes_anses", anios=2).clean()
        with self.assertRaises(ValidationError):
            AgenteInstrumento(agente=agente, concepto="bonificacion").clean()

    def _data_form(self, **extra):
        from core.validators import get_cuil
        from personalizador.instrumentos import CONCEPTOS
        data = {
            "agente_nombres": "Juan", "agente_apellidos": "Perez", "sexo": self.genero.pk,
            "dni": 30111222, "cuil": get_cuil("30111222", "M"), "activdad_central": "1",
        }
        for concepto in CONCEPTOS:
            prefijo = f"instrumentos_{concepto.clave}"
            data.update({f"{prefijo}-TOTAL_FORMS": "0", f"{prefijo}-INITIAL_FORMS": "0"})
        data.update(extra)
        return data

    def test_form_varios_instrumentos_por_concepto_y_limpia_heredado(self):
        from personalizador.forms.agenteforms import AgenteForm
        agente = self._agente(instrumento_bonificacion="1458/2012", instrumento_bonificacion_tipo="DEC")
        p = "instrumentos_bonificacion"
        data = self._data_form(**{
            f"{p}-TOTAL_FORMS": "2",
            # Fila 0: tipo Decreto; la resolucion que quedo en el select oculto se descarta.
            f"{p}-0-tipo": "DEC", f"{p}-0-decreto": self.decreto.pk, f"{p}-0-resolucion": self.res_presidencia.pk,
            f"{p}-1-tipo": "RES", f"{p}-1-resolucion": self.res_directorio.pk,
        })
        form = AgenteForm(data, instance=agente)
        self.assertTrue(form.is_valid(), [form.errors, *(fs.errors for fs in form.formsets.values())])
        form.save()
        agente.refresh_from_db()
        filas = list(agente.instrumentos_legales.filter(concepto="bonificacion").order_by("id"))
        self.assertEqual([(f.decreto, f.resolucion) for f in filas], [(self.decreto, None), (None, self.res_directorio)])
        self.assertIsNone(agente.instrumento_bonificacion)
        self.assertIsNone(agente.instrumento_bonificacion_tipo)

        # Quitar una fila y repetir un instrumento.
        data = self._data_form(**{
            f"{p}-TOTAL_FORMS": "2", f"{p}-INITIAL_FORMS": "2",
            f"{p}-0-id": filas[0].pk, f"{p}-0-tipo": "DEC", f"{p}-0-decreto": self.decreto.pk, f"{p}-0-DELETE": "on",
            f"{p}-1-id": filas[1].pk, f"{p}-1-tipo": "RES", f"{p}-1-resolucion": self.res_directorio.pk,
        })
        form = AgenteForm(data, instance=agente)
        self.assertTrue(form.is_valid())
        form.save()
        self.assertEqual(list(agente.instrumentos_legales.values_list("resolucion", flat=True)), [self.res_directorio.pk])

        data = self._data_form(**{
            f"{p}-TOTAL_FORMS": "2", f"{p}-INITIAL_FORMS": "1",
            f"{p}-0-id": filas[1].pk, f"{p}-0-tipo": "RES", f"{p}-0-resolucion": self.res_directorio.pk,
            f"{p}-1-tipo": "RES", f"{p}-1-resolucion": self.res_directorio.pk,
        })
        form = AgenteForm(data, instance=agente)
        self.assertFalse(form.is_valid())
        self.assertTrue(form.formsets["bonificacion"].non_form_errors())

    def test_antiguedad_suma_todos_los_aportes(self):
        from datetime import date
        from unittest import mock
        from personalizador.models import InstrumentoAgente
        agente = self._agente(fecha_ingreso=date(2020, 1, 1))
        externo = InstrumentoAgente.objects.create(instrumentoagente_tipo="DIS", instrumentoagente_numero="1/20")
        agente.instrumentos_legales.create(concepto="aportes_ley", resolucion=self.res_presidencia, anios=1, meses=6, dias=20)
        agente.instrumentos_legales.create(concepto="aportes_ley", externo=externo, anios=0, meses=6, dias=15)
        agente.instrumentos_legales.create(concepto="aportes_anses", anios=2)
        with mock.patch("personalizador.models.timezone.localdate", return_value=date(2026, 1, 1)):
            self.assertEqual(Agente.objects.get(pk=agente.pk).antiguedad, {"anios": 10, "meses": 1, "dias": 5})

    def test_comando_vincular(self):
        from io import StringIO
        from django.core.management import call_command
        agente = self._agente(
            n_decreto="1458/2012",
            instrumento_contrato_de_servicio="940/32/2015", instrumento_contrato_de_servicio_tipo="RES",
            instrumento_bonificacion="9999/2020", instrumento_bonificacion_tipo="RES",
        )

        # Un instrumento ya cargado del mismo concepto no impide agregar el heredado.
        agente.instrumentos_legales.create(concepto="contrato_servicio", resolucion=self.res_presidencia)

        call_command("vincular_instrumentos_agente", "--dry-run", stdout=StringIO())
        agente.refresh_from_db()
        self.assertFalse(agente.instrumentos_legales.filter(concepto="pase_planta").exists())
        self.assertEqual(agente.n_decreto, "1458/2012")

        call_command("vincular_instrumentos_agente", stdout=StringIO())
        agente.refresh_from_db()
        self.assertEqual(agente.instrumentos_legales.get(concepto="pase_planta").decreto, self.decreto)
        self.assertIsNone(agente.n_decreto)
        self.assertEqual(
            set(agente.instrumentos_legales.filter(concepto="contrato_servicio").values_list("resolucion", flat=True)),
            {self.res_presidencia.pk, self.res_directorio.pk},
        )
        self.assertIsNone(agente.instrumento_contrato_de_servicio_tipo)
        # Sin coincidencia: queda como dato heredado.
        self.assertEqual(agente.instrumento_bonificacion, "9999/2020")
        self.assertTrue(Agente.objects.filter(Agente.q_instrumentos_sin_vincular(), pk=agente.pk).exists())

    def test_popup_resolucion_acta(self):
        from secretariador.forms.instrumentoslegalesform import InstrumentosLegalesResolucionesPopupForm
        base = {
            "instrumentolegalresoluciones_numero": 12, "instrumentolegalresoluciones_ano": "2026",
            "instrumentolegalresoluciones_fecha_aprobacion": "2026-01-10",
        }
        form = InstrumentosLegalesResolucionesPopupForm({**base, "instrumentolegalresoluciones_tipo": "D"})
        self.assertIn("instrumentolegalresoluciones_acta", form.errors)

        form = InstrumentosLegalesResolucionesPopupForm({**base, "instrumentolegalresoluciones_tipo": "D", "instrumentolegalresoluciones_acta": "5"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().instrumentolegalresoluciones_acta, "05")

        form = InstrumentosLegalesResolucionesPopupForm({**base, "instrumentolegalresoluciones_tipo": "P", "instrumentolegalresoluciones_acta": "7"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().instrumentolegalresoluciones_acta, "")

    def test_paginas_y_filtro_sin_vincular(self):
        import json
        usuario = UserModel.objects.create_superuser("admin", "admin@example.com", "x")
        self.client.force_login(usuario)
        vinculado = self._agente()
        vinculado.instrumentos_legales.create(concepto="pase_planta", decreto=self.decreto)
        heredado = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez", sexo=self.genero,
            dni=30111333, cuil="27301113334", instrumento_bonificacion="0074/05/2014", instrumento_bonificacion_tipo="RES",
        )

        respuesta = self.client.get(reverse("personalizador:update-agente", args=[heredado.pk]))
        self.assertContains(respuesta, "Dato heredado sin vincular")
        self.assertContains(respuesta, 'name="instrumentos_bonificacion-TOTAL_FORMS"')
        self.assertContains(respuesta, 'name="instrumentos_bonificacion-__prefix__-tipo"')

        respuesta = self.client.get(reverse("personalizador:ficha-agente", args=[vinculado.pk]))
        self.assertContains(respuesta, reverse("secretariador:update-decreto", args=[self.decreto.pk]))
        respuesta = self.client.get(reverse("personalizador:ficha-agente", args=[heredado.pk]))
        self.assertContains(respuesta, "sin vincular")

        respuesta = self.client.get("/v1/api/datatables/agentes/", {"filters": json.dumps({"instrumentos_sin_vincular": "true"})})
        self.assertEqual([fila["id"] for fila in respuesta.json()["data"]], [heredado.pk])

        respuesta = self.client.get(reverse("secretariador:crear-resolucion"), {"_popup": "1"})
        self.assertContains(respuesta, "popupCreateForm")
        respuesta = self.client.get(reverse("personalizador:crear-instrumentoagente"), {"_popup": "1"})
        self.assertContains(respuesta, 'type="file"')
        respuesta = self.client.get(reverse("personalizador:lista-instrumentoagentes"))
        self.assertEqual(respuesta.status_code, 200)

    def test_popup_sube_pdf(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from personalizador.models import InstrumentoAgente
        self.client.force_login(UserModel.objects.create_superuser("admin", "admin@example.com", "x"))
        pdf = SimpleUploadedFile("disp.pdf", b"%PDF-1.4\n%%EOF\n", content_type="application/pdf")
        respuesta = self.client.post(reverse("personalizador:crear-instrumentoagente"), {
            "_popup": "1", "instrumentoagente_tipo": "DIS", "instrumentoagente_numero": "5160/19", "instrumentoagente": pdf,
        })
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        instrumento = InstrumentoAgente.objects.get(pk=respuesta.json()["id"])
        self.assertTrue(instrumento.instrumentoagente.name.endswith(".pdf"))
        instrumento.instrumentoagente.delete(save=False)


class SituacionAgenteTest(TestCase):
    """Activo es excluyente con retirado/jubilado/fallecido, que si se combinan entre si."""

    def setUp(self):
        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")

    def _agente(self, dni, **kwargs):
        return Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez", sexo=self.genero,
            dni=dni, cuil="20301112223", **kwargs,
        )

    def test_activo_excluye_bajas(self):
        agente = Agente(agente_nombres="Juan", agente_apellidos="Perez", sexo=self.genero, activo=True, jubilado=True)
        with self.assertRaises(ValidationError):
            agente.clean()

    def test_bajas_combinables(self):
        agente = self._agente(30111222, activo=False, retirado=True, jubilado=True, fallecido=True)
        agente.clean()
        self.assertEqual(agente.bajas, ["Retirado", "Jubilado", "Fallecido"])

    def test_constraint_en_base(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._agente(30111222, activo=True, fallecido=True)

    def test_filtro_situacion_datatable(self):
        import json
        self.client.force_login(UserModel.objects.create_superuser("admin", "admin@example.com", "x"))
        activo = self._agente(30111222)
        jubilado = self._agente(30111333, activo=False, jubilado=True)
        fallecido = self._agente(30111444, activo=False, jubilado=True, fallecido=True)
        inactivo = self._agente(30111555, activo=False)

        def ids(filtros):
            respuesta = self.client.get("/v1/api/datatables/agentes/", {"filters": json.dumps(filtros)})
            return {fila["id"] for fila in respuesta.json()["data"]}

        self.assertEqual(ids({"situacion": "activo"}), {activo.pk})
        self.assertEqual(ids({"situacion": "activo,jubilado"}), {activo.pk, jubilado.pk, fallecido.pk})
        self.assertEqual(ids({"situacion": "activo,fallecido"}), {activo.pk, fallecido.pk})
        self.assertEqual(ids({}), {activo.pk, jubilado.pk, fallecido.pk, inactivo.pk})
        self.assertEqual(ids({"situacion_columna": "inactivo"}), {inactivo.pk})
        self.assertEqual(ids({"situacion_columna": "fallecido"}), {fallecido.pk})


class ReporteLicenciasPorOficinaTest(TestCase):
    """Reportes > Licencias por Oficina (personalizador/views/reportesviews.py)."""

    def setUp(self):
        from personalizador.models import Directorio, Gerencia, Oficina
        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        directorio = Directorio.objects.create(directorio_nombre="Directorio", directorio_cuof="1")
        gerencia = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia Test")
        self.oficina_directorio = Oficina.objects.create(cargo_directorio=directorio)
        self.oficina_gerencia = Oficina.objects.create(cargo_directorio=directorio, cargo_gerencia=gerencia)
        self.tipo_anual = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre="Anual",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        PeriodoLicencia.objects.create(
            periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=2024,
            periodolicencia_apertura=date(2024, 12, 15), periodolicencia_fecha_limite_solicitud=date(2025, 3, 31),
        )
        self.ana = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez", sexo=genero, dni=30222333, cuil="27302223334",
            fecha_ingreso=date(2000, 1, 1), oficina=self.oficina_directorio,
        )
        self.juan = Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez", sexo=genero, dni=30111222, cuil="20301112223",
            fecha_ingreso=date(2000, 1, 1), oficina=self.oficina_gerencia,
        )
        Agente.objects.create(
            agente_nombres="Inactivo", agente_apellidos="Baja", sexo=genero, dni=30333444, cuil="20303334445",
            fecha_ingreso=date(2000, 1, 1), oficina=self.oficina_directorio, activo=False,
        )
        licencia = LicenciaPermiso(
            licenciapermiso_agente=self.ana, licenciapermiso_tipo=self.tipo_anual,
            licenciapermiso_fecha_desde=date(2024, 12, 20), licenciapermiso_cantidad=10,
        )
        licencia.full_clean()
        licencia.save()
        self.url = reverse("personalizador:reporte-licencias-por-oficina")

    def _login(self, *codenames):
        usuario = UserModel.objects.create_user("rrhh", "rrhh@example.com", "x")
        for codename in codenames:
            usuario.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        self.client.force_login(usuario)

    def test_requiere_permiso_de_licencias(self):
        self._login("view_agente")
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_lista_agentes_activos_de_la_oficina_con_disponibles(self):
        self._login("view_licenciapermiso")
        respuesta = self.client.get(self.url, {"oficina": self.oficina_directorio.pk, "anio": 2024})
        self.assertEqual(respuesta.status_code, 200)
        filas = respuesta.context["filas"]
        self.assertEqual([fila["agente"] for fila in filas], [self.ana])
        self.assertEqual(filas[0]["anual"]["correspondientes"], 49)
        self.assertEqual(filas[0]["anual"]["disponibles"], 39)
        self.assertContains(respuesta, "Gomez, Ana")

        # Con dependientes: la oficina de Directorio incluye la Gerencia que cuelga de el.
        respuesta = self.client.get(self.url, {"oficina": self.oficina_directorio.pk, "anio": 2024, "incluir_dependientes": "on"})
        self.assertEqual([fila["agente"] for fila in respuesta.context["filas"]], [self.ana, self.juan])
        self.assertTrue(respuesta.context["varias_oficinas"])

    def test_incluir_designados_temporalmente(self):
        self._login("view_licenciapermiso")
        self.juan.cargo_interno = self.oficina_directorio
        self.juan.save()
        sin_oficina = Agente.objects.create(
            agente_nombres="Luis", agente_apellidos="Sosa", sexo=self.ana.sexo, dni=30444555, cuil="20304445556",
            fecha_ingreso=date(2000, 1, 1), cargo_interno=self.oficina_directorio,
        )
        parametros = {"oficina": self.oficina_directorio.pk, "anio": 2024}
        respuesta = self.client.get(self.url, parametros)
        self.assertEqual([fila["agente"] for fila in respuesta.context["filas"]], [self.ana])

        respuesta = self.client.get(self.url, {**parametros, "incluir_designados": "on"})
        filas = respuesta.context["filas"]
        self.assertEqual([fila["agente"] for fila in filas], [self.ana, self.juan, sin_oficina])
        self.assertEqual([fila["agente"].designado for fila in filas], [False, True, True])
        self.assertTrue(respuesta.context["varias_oficinas"])
        self.assertContains(respuesta, "Designación temporal")

    def test_sin_filtro_solo_muestra_el_formulario(self):
        self._login("view_licenciapermiso")
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn("filas", respuesta.context)
        self.assertContains(respuesta, 'name="oficina"')
        # La tarjeta del menu Reportes aparece para quien tiene el permiso.
        self.assertContains(respuesta, f'href="{self.url}"')


class ImportarRegistroLicenciasTest(TestCase):
    """Comando importar_registro_licencias: registro dia a dia del sistema de
    asistencia (una fila por licencia, agente por DNI)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        masculino = GeneroAgente.objects.get_or_create(generoagente_nombre="Masculino")[0]
        femenino = GeneroAgente.objects.get_or_create(generoagente_nombre="Femenino")[0]
        self.juan = Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez", sexo=masculino,
            dni=20111222, cuil="20201112223", fecha_ingreso=date(2000, 1, 1),
        )
        self.ana = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Lopez", sexo=femenino,
            dni=27333444, cuil="27273334445", fecha_ingreso=date(2000, 1, 1),
        )
        self.fuera_del_registro = Agente.objects.create(
            agente_nombres="Luis", agente_apellidos="Diaz", sexo=masculino,
            dni=22555666, cuil="20225556667", fecha_ingreso=date(2000, 1, 1),
        )

        def tipo(categoria, nombre, unidad="DC"):
            return TipoLicenciaPermiso.objects.create(
                tipolicenciapermiso_categoria=categoria, tipolicenciapermiso_nombre=nombre,
                tipolicenciapermiso_unidad=unidad, tipolicenciapermiso_tope_periodo="VAR",
            )
        self.anual = tipo("LOR", "Anual")
        self.adelanto = tipo("LOR", "Anual Proporcional")
        self.salud = tipo("LOR", "Motivos de Salud (Enfermedad o lesión común)")
        self.particulares = tipo("PER", "Razones Particulares", unidad="HS")
        self.examenes = tipo("LEX", "Permiso por Exámenes", unidad="DH")
        self.psa = tipo("LEX", "Exámenes de Control PSA")
        self.papanicolau = tipo("LEX", "Examen de Papanicolau y/o Mamografía")
        for anio in (2025, 2026):
            PeriodoLicencia.objects.create(
                periodolicencia_categoria="LOR_ANUAL", periodolicencia_anio=anio,
                periodolicencia_apertura=date(anio, 12, 15), periodolicencia_fecha_limite_solicitud=date(anio + 1, 3, 31),
            )

    def _xlsx(self, filas):
        import openpyxl
        import os
        wb = openpyxl.Workbook()
        ws = wb.active
        for titulo in ("", "", "", "Salir del registro", "Hora de exportación: x", "Operador: x", "Periodo: x"):
            ws.append([titulo])
        ws.append(["Nombre", "ID", "Tipo de permiso", "Fecha de inicio de la salida", "Fecha de finalización de la salida", "Comentario"])
        for fila in filas:
            ws.append(list(fila))
        ruta = os.path.join(self.tmp.name, "registro.xlsx")
        wb.save(ruta)
        return ruta

    def _importar(self, filas, *extra):
        from io import StringIO
        from django.core.management import call_command
        import os
        ruta = self._xlsx(filas)
        call_command(
            "importar_registro_licencias", "--file", ruta,
            "--errores-file", os.path.join(self.tmp.name, "errores.xlsx"), *extra, stdout=StringIO(),
        )

    def _licencia(self, agente, tipo):
        return LicenciaPermiso.objects.get(licenciapermiso_agente=agente, licenciapermiso_tipo=tipo)

    def test_loa_va_al_periodo_del_rotulo_y_distingue_anual_de_adelanto(self):
        self._importar([
            ("JUAN PEREZ", "20111222", "L.O.A 2025", "2026-02-02", "2026-02-11", "-"),
            ("ANA LOPEZ", "27333444", "L.O.A 2026", "2026-09-07", "2026-09-08", "-"),
        ])
        anual = self._licencia(self.juan, self.anual)
        self.assertEqual(anual.licenciapermiso_periodo.periodolicencia_anio, 2025)
        self.assertEqual(anual.licenciapermiso_cantidad, 10)
        self.assertEqual(anual.licenciapermiso_fecha_hasta, date(2026, 2, 11))
        self.assertEqual(dias_usados(self.juan, self.anual, 2025), 10)
        self.assertEqual(dias_usados(self.juan, self.anual, 2026), 0)

        adelanto = self._licencia(self.ana, self.adelanto)
        self.assertEqual(adelanto.licenciapermiso_periodo.periodolicencia_anio, 2026)

    def test_cantidad_segun_unidad_y_art_52_53_segun_sexo(self):
        self._importar([
            # Viernes a lunes: 4 corridos, 2 habiles.
            ("JUAN PEREZ", "20111222", "Motivos Salud 14A", "2026-03-06", "2026-03-09", "Certificado"),
            ("JUAN PEREZ", "20111222", "Permiso Examen Art. 36", "2026-03-13", "2026-03-16", "-"),
            ("JUAN PEREZ", "20111222", "Art 50 inc4 Razones Particulares", "2026-03-20", "2026-03-20", "-"),
            ("JUAN PEREZ", "20111222", "Art 52 53", "2026-04-01", "2026-04-01", "-"),
            ("ANA LOPEZ", "27333444", "Art 52 53", "2026-04-01", "2026-04-01", "-"),
        ])
        salud = self._licencia(self.juan, self.salud)
        self.assertEqual(salud.licenciapermiso_cantidad, 4)
        self.assertTrue(salud.licenciapermiso_motivo.endswith("Motivos Salud 14A. Certificado"))
        self.assertEqual(self._licencia(self.juan, self.examenes).licenciapermiso_cantidad, 2)
        self.assertEqual(self._licencia(self.juan, self.particulares).licenciapermiso_cantidad, round(6.5))
        self.assertTrue(LicenciaPermiso.objects.filter(licenciapermiso_agente=self.juan, licenciapermiso_tipo=self.psa).exists())
        self.assertTrue(LicenciaPermiso.objects.filter(licenciapermiso_agente=self.ana, licenciapermiso_tipo=self.papanicolau).exists())

    def test_ignora_rotulos_sin_tipo_y_no_importables(self):
        self._importar([
            ("JUAN PEREZ", "20111222", "Comisión de Servicios", "2026-03-06", "2026-03-06", "-"),
            ("JUAN PEREZ", "20111222", "Permiso Justificado", "2026-03-09", "2026-03-09", "-"),
        ])
        self.assertFalse(LicenciaPermiso.objects.exists())

    def test_respeta_licencia_cargada_a_mano_superpuesta(self):
        manual = LicenciaPermiso.objects.create(
            licenciapermiso_agente=self.juan, licenciapermiso_tipo=self.salud,
            licenciapermiso_fecha_desde=date(2026, 3, 9), licenciapermiso_cantidad=1,
        )
        self._importar([("JUAN PEREZ", "20111222", "Motivos Salud 14A", "2026-03-06", "2026-03-10", "-")])
        self.assertEqual(list(LicenciaPermiso.objects.all()), [manual])

    def test_anula_sinteticos_reemplazados_solo_de_agentes_del_registro(self):
        from personalizador.licencias import LICENCIA_IMPORTADA_MOTIVO_PREFIJO
        def sintetico(agente, hoja, anio):
            return LicenciaPermiso.objects.create(
                licenciapermiso_agente=agente, licenciapermiso_tipo=self.salud,
                licenciapermiso_fecha_desde=date(anio, 1, 1), licenciapermiso_cantidad=5,
                licenciapermiso_motivo=f"{LICENCIA_IMPORTADA_MOTIVO_PREFIJO} Total anual registrado en la hoja '{hoja}' para {anio}.",
            )
        reemplazado = sintetico(self.juan, "MOTIVOS DE SALUD 2026", 2026)
        otra_hoja = sintetico(self.juan, "MOTIVOS DE SALUD 2025", 2025)
        ajeno = sintetico(self.fuera_del_registro, "MOTIVOS DE SALUD 2026", 2026)

        self._importar([("JUAN PEREZ", "20111222", "Motivos Salud 14A", "2026-03-06", "2026-03-06", "-")])

        for licencia in (reemplazado, otra_hoja, ajeno):
            licencia.refresh_from_db()
        self.assertTrue(reemplazado.licenciapermiso_anulada)
        self.assertFalse(otra_hoja.licenciapermiso_anulada)
        self.assertFalse(ajeno.licenciapermiso_anulada)
        self.assertEqual(dias_usados(self.juan, self.salud, 2026), 1)

    def test_reejecutar_no_duplica_y_dry_run_no_guarda(self):
        filas = [("JUAN PEREZ", "20111222", "Motivos Salud 14A", "2026-03-06", "2026-03-09", "-")]
        self._importar(filas, "--dry-run")
        self.assertFalse(LicenciaPermiso.objects.exists())
        self._importar(filas)
        self._importar(filas)
        self.assertEqual(LicenciaPermiso.objects.count(), 1)


class LicenciaResolucionPresidenciaTest(TestCase):
    """Licencias de tipos con `requiere_resolucion`: se cargan con N° de Actuación
    Electrónica, quedan pendientes hasta vincular la Resolución de Presidencia, cuyo
    texto (.docx) se genera desde el sistema."""

    def setUp(self):
        from secretariador.models import InstrumentosLegalesResoluciones

        genero, _ = GeneroAgente.objects.get_or_create(generoagente_nombre="Masculino")
        self.agente = Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez",
            sexo=genero, dni=30111222, cuil="20301112223",
            fecha_ingreso=date(2000, 1, 1),
        )
        self.tipo = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="LEX", tipolicenciapermiso_nombre="Asuntos Particulares",
            tipolicenciapermiso_articulo="Art. 40", tipolicenciapermiso_unidad="DC",
            tipolicenciapermiso_tope_periodo="VEZ", tipolicenciapermiso_remunerada="NO",
            tipolicenciapermiso_requiere_resolucion=True,
        )
        self.tipo_sin_resolucion = TipoLicenciaPermiso.objects.create(
            tipolicenciapermiso_categoria="PER", tipolicenciapermiso_nombre="Examen",
            tipolicenciapermiso_unidad="DC", tipolicenciapermiso_tope_periodo="VAR",
        )
        self.resolucion = InstrumentosLegalesResoluciones.objects.create(
            instrumentolegalresoluciones_tipo="P", instrumentolegalresoluciones_numero=15,
            instrumentolegalresoluciones_ano="2026", instrumentolegalresoluciones_fecha_aprobacion=date(2026, 3, 5),
        )
        self.resolucion_directorio = InstrumentosLegalesResoluciones.objects.create(
            instrumentolegalresoluciones_tipo="D", instrumentolegalresoluciones_numero=16,
            instrumentolegalresoluciones_acta="10", instrumentolegalresoluciones_ano="2026",
        )

    def _licencia(self, numero=123, tipo=None, **kwargs):
        datos = dict(
            licenciapermiso_agente=self.agente, licenciapermiso_tipo=tipo or self.tipo,
            licenciapermiso_fecha_desde=date(2026, 3, 1), licenciapermiso_fecha_hasta=date(2026, 3, 10),
            licenciapermiso_cantidad=10,
            licenciapermiso_actuacion_ano=2026 if numero is not None else None,
            licenciapermiso_actuacion_numero=numero,
        )
        datos.update(kwargs)
        return LicenciaPermiso(**datos)

    def _guardar(self, licencia):
        licencia.full_clean()
        licencia.save()
        licencia.refresh_from_db()
        return licencia

    def test_actuacion_obligatoria_si_el_tipo_requiere_resolucion(self):
        with self.assertRaises(ValidationError) as ctx:
            self._licencia(numero=None).full_clean()
        self.assertIn("licenciapermiso_actuacion_numero", ctx.exception.message_dict)

    def test_actuacion_no_obligatoria_para_otros_tipos(self):
        self._licencia(numero=None, tipo=self.tipo_sin_resolucion).full_clean()

    def test_historica_sin_actuacion_se_puede_editar(self):
        """El registro histórico (cargado antes de marcar el tipo) no exige actuación al editarlo."""
        licencia = self._licencia(numero=None, tipo=self.tipo_sin_resolucion)
        licencia.save()
        licencia.licenciapermiso_tipo = self.tipo
        licencia.licenciapermiso_motivo = "Corrección"
        licencia.full_clean()

    def test_actuacion_formato_y_unica(self):
        licencia = self._guardar(self._licencia())
        self.assertEqual(licencia.licenciapermiso_actuacion, "E10-2026-123-AE")
        self.assertEqual(licencia.actuacion_display, "E10-2026-123-AE")
        with self.assertRaises(ValidationError):
            self._licencia(licenciapermiso_fecha_desde=date(2026, 5, 1), licenciapermiso_fecha_hasta=date(2026, 5, 2), licenciapermiso_cantidad=2).full_clean()

    def test_pendiente_hasta_vincular_resolucion(self):
        licencia = self._guardar(self._licencia())
        historica = self._licencia(numero=None, tipo=self.tipo_sin_resolucion)
        historica.save()
        self.assertTrue(licencia.pendiente_resolucion)
        self.assertIsNone(licencia.licenciapermiso_fecha_otorgamiento)
        self.assertEqual(list(LicenciaPermiso.objects.pendientes_de_resolucion()), [licencia])

        licencia.licenciapermiso_instrumento_resolucion = self.resolucion
        licencia = self._guardar(licencia)
        self.assertFalse(licencia.pendiente_resolucion)
        self.assertEqual(licencia.licenciapermiso_fecha_otorgamiento, date(2026, 3, 5))
        self.assertFalse(LicenciaPermiso.objects.pendientes_de_resolucion().exists())

    def test_anulada_no_queda_pendiente(self):
        licencia = self._guardar(self._licencia())
        licencia.licenciapermiso_anulada = True
        licencia.save()
        self.assertFalse(LicenciaPermiso.objects.pendientes_de_resolucion().exists())

    def test_solo_resolucion_de_presidencia(self):
        licencia = self._licencia(licenciapermiso_instrumento_resolucion=self.resolucion_directorio)
        with self.assertRaises(ValidationError):
            licencia.full_clean()

    def test_datos_bloqueados_con_resolucion(self):
        licencia = self._licencia(licenciapermiso_instrumento_resolucion=self.resolucion)
        licencia = self._guardar(licencia)
        licencia.licenciapermiso_cantidad = 5
        licencia.licenciapermiso_fecha_hasta = date(2026, 3, 5)
        with self.assertRaises(ValidationError):
            licencia.full_clean()
        # Quitando la resolución se puede corregir.
        licencia.licenciapermiso_instrumento_resolucion = None
        licencia.full_clean()

    def test_texto_editado_se_descarta_si_cambian_los_datos(self):
        licencia = self._guardar(self._licencia())
        licencia.licenciapermiso_texto_resolucion = {"parrafos": ["x"], "articulo_uno": "y"}
        licencia.save(update_fields=["licenciapermiso_texto_resolucion"])
        licencia.licenciapermiso_motivo = "Sin cambios relevantes"
        licencia.save()
        licencia.refresh_from_db()
        self.assertIsNotNone(licencia.licenciapermiso_texto_resolucion)
        licencia.licenciapermiso_cantidad = 9
        licencia.licenciapermiso_fecha_hasta = date(2026, 3, 9)
        licencia.save()
        licencia.refresh_from_db()
        self.assertIsNone(licencia.licenciapermiso_texto_resolucion)

    def test_texto_calculado(self):
        from personalizador import resolucion_licencia

        licencia = self._guardar(self._licencia())
        parrafos, articulos = resolucion_licencia.calcular_texto(licencia)
        self.assertIn("Art. 40 de la Ley Nº645-A", parrafos[0])
        self.assertIn("desde el 01/03/2026 hasta el 10/03/2026 inclusive", parrafos[0])
        self.assertIn("D.N.I. Nº30.111.222", parrafos[0])
        self.assertIn("sin goce de haberes", articulos[0])
        self.assertTrue(articulos[0].startswith("Otórgase al agente Sr. Juan Perez"))
        self.assertEqual(articulos[1], resolucion_licencia.ARTICULO_RRHH)
        self.assertEqual(resolucion_licencia.visto_texto(licencia), "La Actuación Electrónica NºE10-2026-123-AE; y ")

    def test_docx_se_genera(self):
        import io
        from docx import Document
        from personalizador import resolucion_licencia

        base = io.BytesIO()
        Document().save(base)
        base.seek(0)
        licencia = self._guardar(self._licencia())
        out = resolucion_licencia.build_resolucion_licencia_docx(
            base, visto=resolucion_licencia.visto_texto(licencia),
            parrafos=["Que uno;"], articulos=["Otórgase.", "Notifíquese.", "Comuníquese a Liquidaciones."],
        )
        texto = "\n".join(p.text for p in Document(out).paragraphs)
        self.assertIn("E10-2026-123-AE", texto)
        self.assertIn("Por ello;", texto)
        self.assertIn("Artículo 3º: Comuníquese a Liquidaciones.", texto)
        # El cierre es siempre el último artículo, numerado a continuación.
        self.assertIn("Artículo 4º: Regístrese, comuníquese y archívese.", texto)

    def _plantilla(self, **kwargs):
        from personalizador.models import PlantillaResolucionLicencia
        datos = dict(
            plantilla_tipo=self.tipo,
            plantilla_considerandos="Que {agente} solicita {tipo} por {cantidad} {periodo};\n\nQue corresponde;",
            plantilla_articulos="Otórgase {al_agente} licencia {remuneracion}.\n\nNotifíquese a {el_la} agente.",
        )
        datos.update(kwargs)
        return PlantillaResolucionLicencia(**datos)

    def test_plantilla_rechaza_marcadores_inexistentes(self):
        plantilla = self._plantilla(plantilla_articulos="Otórgase a {agente.__class__} {inexistente}.")
        with self.assertRaises(ValidationError) as ctx:
            plantilla.full_clean()
        self.assertIn("{agente.__class__}", str(ctx.exception))
        self.assertIn("{inexistente}", str(ctx.exception))

    def test_texto_desde_plantilla_y_restablecer(self):
        from personalizador import resolucion_licencia

        plantilla = self._plantilla()
        plantilla.full_clean()
        plantilla.save()
        licencia = self._guardar(self._licencia())
        parrafos, articulos = resolucion_licencia.texto_vigente(licencia)
        self.assertEqual(parrafos[0], "Que el agente Sr. Juan Perez – D.N.I. Nº30.111.222 solicita Asuntos Particulares por 10 días corridos desde el 01/03/2026 hasta el 10/03/2026 inclusive;")
        self.assertEqual(articulos, ["Otórgase al agente Sr. Juan Perez – D.N.I. Nº30.111.222 licencia sin goce de haberes.", "Notifíquese a el agente."])

        # Texto editado: no lo pisa un cambio posterior de la plantilla.
        licencia.licenciapermiso_texto_resolucion = {"parrafos": ["editado"], "articulos": ["art"]}
        licencia.save(update_fields=["licenciapermiso_texto_resolucion"])
        plantilla.plantilla_articulos = "Nuevo artículo."
        plantilla.save()
        self.assertEqual(resolucion_licencia.texto_vigente(licencia), (["editado"], ["art"]))

    def test_vista_editar_texto(self):
        from unittest import mock
        user = UserModel.objects.create_user(username="rrhh2", password="pass1234!")
        user.user_permissions.add(Permission.objects.get(codename="change_licenciapermiso", content_type__app_label="personalizador"))
        self.client.login(username="rrhh2", password="pass1234!")
        licencia = self._guardar(self._licencia())
        url = reverse("personalizador:resolucion-licenciapermiso-texto", args=[licencia.pk])
        datos = {
            "parrafos-TOTAL_FORMS": "2", "parrafos-INITIAL_FORMS": "2",
            "parrafos-0-texto": "Que uno;", "parrafos-1-texto": "Que dos;", "parrafos-1-DELETE": "on",
            "articulos-TOTAL_FORMS": "3", "articulos-INITIAL_FORMS": "2",
            "articulos-0-texto": "Otórgase.", "articulos-1-texto": "Notifíquese.", "articulos-2-texto": "Comuníquese.",
            "accion": "guardar",
        }
        with mock.patch("personalizador.views.licenciapermisoviews.EncabezadoDocumento.vigente", return_value=object()):
            self.assertEqual(self.client.get(url).status_code, 200)
            resp = self.client.post(url, datos)
            self.assertEqual(resp.status_code, 302)
            licencia.refresh_from_db()
            self.assertEqual(licencia.licenciapermiso_texto_resolucion, {
                "parrafos": ["Que uno;"], "articulos": ["Otórgase.", "Notifíquese.", "Comuníquese."],
            })
            self.client.post(url, {"accion": "restablecer"})
            licencia.refresh_from_db()
            self.assertIsNone(licencia.licenciapermiso_texto_resolucion)

    def test_vistas_plantilla(self):
        user = UserModel.objects.create_user(username="rrhh3", password="pass1234!")
        self.client.login(username="rrhh3", password="pass1234!")
        url_lista = reverse("personalizador:lista-plantillaresolucionlicencias")
        self.assertEqual(self.client.get(url_lista).status_code, 403)
        for codename in ("view_plantillaresolucionlicencia", "add_plantillaresolucionlicencia"):
            user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        resp = self.client.get(url_lista)
        self.assertContains(resp, "Asuntos Particulares")  # tipo sin plantilla
        resp = self.client.get(reverse("personalizador:crear-plantillaresolucionlicencia"))
        self.assertContains(resp, "{periodo}")

    def test_vistas_de_resolucion(self):
        user = UserModel.objects.create_user(username="rrhh", password="pass1234!")
        self.client.login(username="rrhh", password="pass1234!")
        licencia = self._guardar(self._licencia())
        url_texto = reverse("personalizador:resolucion-licenciapermiso-texto", args=[licencia.pk])
        self.assertEqual(self.client.get(url_texto).status_code, 403)

        user.user_permissions.add(Permission.objects.get(codename="change_licenciapermiso", content_type__app_label="personalizador"))
        # Sin documento base cargado no se puede generar.
        self.assertEqual(self.client.get(url_texto).status_code, 500)
        # Licencia sin actuación: no hay resolución que generar.
        historica = self._licencia(numero=None, tipo=self.tipo_sin_resolucion)
        historica.save()
        resp = self.client.get(reverse("personalizador:resolucion-licenciapermiso-docx", args=[historica.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_formulario_bloquea_campos_con_resolucion(self):
        from personalizador.forms.licenciapermisoforms import LicenciaPermisoForm

        licencia = self._guardar(self._licencia(licenciapermiso_instrumento_resolucion=self.resolucion))
        form = LicenciaPermisoForm(instance=licencia)
        self.assertTrue(form.fields["licenciapermiso_cantidad"].disabled)
        self.assertTrue(form.fields["licenciapermiso_actuacion_numero"].disabled)
        self.assertFalse(form.fields["licenciapermiso_motivo"].disabled)


class EstructuraOrganicaProtegidaTest(TestCase):
    """Eliminar una unidad del organigrama no debe arrastrar agentes ni otras unidades:
    los FK de la jerarquia y Agente.oficina/cargo_interno son PROTECT, y la autoridad a
    cargo es SET_NULL (dar de baja al agente no borra la unidad que dirige)."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia, Oficina

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(
            gerencia_directorio=self.directorio, gerencia_nombre="Gerencia", gerencia_cuof="G-1",
        )
        self.direccion = Direccion.objects.create(
            direccion_gerencia=self.gerencia, direccion_nombre="Direccion", direccion_cuof="DI-1",
        )
        self.departamento = Departamento.objects.create(
            departamento_direccion=self.direccion, departamento_nombre="Departamento", departamento_cuof="DE-1",
        )
        self.oficina = self.departamento.oficina_principal()

    def _agente(self, **kwargs):
        return Agente.objects.create(
            agente_nombres="Juan", agente_apellidos="Perez",
            sexo=self.genero, dni=30111222, cuil="20301112223", **kwargs,
        )

    def test_no_se_puede_eliminar_oficina_con_agentes(self):
        from django.db.models import ProtectedError

        agente = self._agente(oficina=self.oficina)
        with self.assertRaises(ProtectedError):
            self.oficina.delete()
        self.assertTrue(Agente.objects.filter(pk=agente.pk).exists())

    def test_no_se_puede_eliminar_oficina_con_designacion_temporal(self):
        from django.db.models import ProtectedError

        self._agente(cargo_interno=self.oficina)
        with self.assertRaises(ProtectedError):
            self.oficina.delete()

    def test_oficina_sin_agentes_se_elimina(self):
        from personalizador.models import Oficina

        self.oficina.delete()
        self.assertFalse(Oficina.objects.filter(pk=self.oficina.pk).exists())

    def test_no_se_puede_eliminar_unidad_con_dependencias(self):
        from django.db.models import ProtectedError

        for unidad in (self.departamento, self.direccion, self.gerencia, self.directorio):
            with self.subTest(unidad=type(unidad).__name__), self.assertRaises(ProtectedError):
                unidad.delete()

    def test_eliminar_autoridad_a_cargo_no_elimina_la_unidad(self):
        agente = self._agente()
        self.gerencia.gerencia_autoridad_a_cargo_fk = agente
        self.gerencia.save()

        agente.delete()

        self.gerencia.refresh_from_db()
        self.assertIsNone(self.gerencia.gerencia_autoridad_a_cargo_fk)


class OrganigramaBajaYReestructuracionTest(TestCase):
    """Unidades dadas de baja en vez de eliminadas, sincronizacion de los niveles copiados
    al cambiar la dependencia de una unidad, y reestructuracion de oficinas."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia, Oficina

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.presidencia = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.vocalia = Directorio.objects.create(directorio_nombre="Vocalia", directorio_cuof="D-2")
        self.gerencia_a = Gerencia.objects.create(gerencia_directorio=self.presidencia, gerencia_nombre="Gerencia A", gerencia_cuof="G-A")
        self.gerencia_b = Gerencia.objects.create(gerencia_directorio=self.presidencia, gerencia_nombre="Gerencia B", gerencia_cuof="G-B")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia_a, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.departamento = Departamento.objects.create(
            departamento_direccion=self.direccion, departamento_gerencia=self.gerencia_a,
            departamento_nombre="Departamento", departamento_cuof="DE-1",
        )
        # Cada unidad crea su Oficina al guardarse.
        self.oficina_departamento = self.departamento.oficina_principal()
        self.oficina_direccion = self.direccion.oficina_principal()
        self.oficina_gerencia_b = self.gerencia_b.oficina_principal()

    def _agente(self, dni, **kwargs):
        return Agente.objects.create(
            agente_nombres="Juan", agente_apellidos=f"Perez {dni}",
            sexo=self.genero, dni=dni, cuil=f"20{dni}3", **kwargs,
        )

    # --- sincronizacion de la jerarquia ---

    def test_oficina_deriva_los_niveles_de_su_nodo(self):
        o = self.oficina_departamento
        self.assertEqual(
            (o.cargo_directorio, o.cargo_gerencia, o.cargo_direccion),
            (self.presidencia, self.gerencia_a, self.direccion),
        )

    def test_mover_direccion_a_otra_gerencia_actualiza_departamentos_y_oficinas(self):
        self.direccion.direccion_gerencia = self.gerencia_b
        self.direccion.save()

        self.departamento.refresh_from_db()
        self.oficina_departamento.refresh_from_db()
        self.oficina_direccion.refresh_from_db()
        self.assertEqual(self.departamento.departamento_gerencia, self.gerencia_b)
        self.assertEqual(self.oficina_departamento.cargo_gerencia, self.gerencia_b)
        self.assertEqual(self.oficina_direccion.cargo_gerencia, self.gerencia_b)
        self.assertEqual(
            self.oficina_departamento.cargos_history.first().history_change_reason,
            "Sincronización de jerarquía del organigrama",
        )

    def test_mover_direccion_directo_a_un_directorio(self):
        self.direccion.direccion_gerencia = None
        self.direccion.direccion_directorio = self.vocalia
        self.direccion.save()

        self.oficina_departamento.refresh_from_db()
        self.assertIsNone(self.oficina_departamento.cargo_gerencia)
        self.assertEqual(self.oficina_departamento.cargo_directorio, self.vocalia)

    def test_mover_gerencia_a_otro_directorio(self):
        self.gerencia_a.gerencia_directorio = self.vocalia
        self.gerencia_a.save()

        self.oficina_departamento.refresh_from_db()
        self.assertEqual(self.oficina_departamento.cargo_directorio, self.vocalia)

    def test_oficina_rechaza_nivel_que_no_corresponde(self):
        from personalizador.models import Oficina

        oficina = Oficina(cargo_departamento=self.departamento, cargo_gerencia=self.gerencia_b)
        with self.assertRaises(ValidationError) as ctx:
            oficina.full_clean()
        self.assertIn("cargo_gerencia", ctx.exception.message_dict)

    # --- baja de unidades ---

    def test_baja_de_oficina_con_agentes_activos_se_rechaza(self):
        self._agente(30000001, oficina=self.oficina_departamento)
        self.oficina_departamento.activo = False
        with self.assertRaises(ValidationError):
            self.oficina_departamento.full_clean()

    def test_agentes_inactivos_no_bloquean_la_baja(self):
        self._agente(30000001, oficina=self.oficina_departamento, activo=False, jubilado=True)
        self.oficina_departamento.activo = False
        self.oficina_departamento.full_clean()

    def test_baja_de_unidad_da_de_baja_su_oficina_y_registra_la_fecha(self):
        self.departamento.activo = False
        self.departamento.full_clean()
        self.departamento.save()

        self.oficina_departamento.refresh_from_db()
        self.assertEqual(self.departamento.fecha_baja, date.today())
        self.assertFalse(self.oficina_departamento.activo)

        self.departamento.activo = True
        self.departamento.save()
        self.assertIsNone(self.departamento.fecha_baja)

    def test_baja_de_unidad_con_dependientes_activos_se_rechaza(self):
        self.direccion.activo = False
        with self.assertRaises(ValidationError) as ctx:
            self.direccion.full_clean()
        self.assertIn("Departamento", ctx.exception.message_dict["activo"][0])

    def test_no_se_puede_reactivar_bajo_un_padre_dado_de_baja(self):
        self.departamento.activo = False
        self.departamento.save()
        self.direccion.activo = False
        self.direccion.full_clean()
        self.direccion.save()

        self.departamento.activo = True
        with self.assertRaises(ValidationError):
            self.departamento.full_clean()

    def test_no_se_asigna_un_agente_a_una_oficina_dada_de_baja(self):
        self.oficina_direccion.activo = False
        self.oficina_direccion.save()

        agente = self._agente(30000001, oficina=self.oficina_departamento)
        agente.oficina = self.oficina_direccion
        with self.assertRaises(ValidationError) as ctx:
            agente.full_clean()
        self.assertIn("oficina", ctx.exception.message_dict)

    def test_agente_que_ya_estaba_en_oficina_dada_de_baja_se_puede_editar(self):
        jubilado = self._agente(30000001, oficina=self.oficina_direccion, activo=False, jubilado=True)
        self.oficina_direccion.activo = False
        self.oficina_direccion.save()

        jubilado.agente_nombres = "Juan Carlos"
        jubilado.clean()  # no levanta: la oficina no cambio

    def test_widget_de_oficina_para_agentes_solo_ofrece_activas(self):
        from personalizador.views.ajaxviews import oficinaactivawidget, oficinawidget
        from personalizador.models import Oficina

        self.oficina_direccion.activo = False
        self.oficina_direccion.save()
        activa = oficinaactivawidget(queryset=Oficina.objects.all()).get_queryset()
        todas = oficinawidget(queryset=Oficina.objects.all()).get_queryset()
        self.assertNotIn(self.oficina_direccion, activa)
        self.assertIn(self.oficina_direccion, todas)

    # --- reestructuracion ---

    def test_reestructurar_mueve_agentes_y_da_de_baja_origen_y_su_unidad(self):
        from personalizador.organigrama import reestructurar_oficinas

        activo = self._agente(30000001, oficina=self.oficina_departamento)
        jubilado = self._agente(30000002, oficina=self.oficina_departamento, activo=False, jubilado=True)
        designado = self._agente(30000003, oficina=self.oficina_direccion, cargo_interno=self.oficina_departamento)
        designado_al_destino = self._agente(30000004, oficina=self.oficina_gerencia_b, cargo_interno=self.oficina_departamento)

        resultado = reestructurar_oficinas(
            [self.oficina_departamento], self.oficina_gerencia_b,
            motivo="Resolución 1234/2026", fecha=date(2026, 12, 1),
        )

        for a in (activo, jubilado, designado, designado_al_destino):
            a.refresh_from_db()
        self.oficina_departamento.refresh_from_db()
        self.departamento.refresh_from_db()

        self.assertEqual(activo.oficina, self.oficina_gerencia_b)
        self.assertEqual(activo.agente_history.first().history_change_reason, "Resolución 1234/2026")
        self.assertEqual(jubilado.oficina, self.oficina_departamento)
        self.assertEqual(designado.oficina, self.oficina_direccion)
        self.assertEqual(designado.cargo_interno, self.oficina_gerencia_b)
        self.assertIsNone(designado_al_destino.cargo_interno)

        self.assertFalse(self.oficina_departamento.activo)
        self.assertEqual(self.oficina_departamento.fecha_baja, date(2026, 12, 1))
        self.assertEqual(self.oficina_departamento.sucesora, self.oficina_gerencia_b)
        self.assertFalse(self.departamento.activo)
        self.assertEqual(resultado.unidades_dadas_de_baja, [self.departamento])

    def test_reestructurar_informa_unidades_que_siguen_activas(self):
        from personalizador.organigrama import reestructurar_oficinas

        resultado = reestructurar_oficinas(
            [self.oficina_direccion], self.oficina_gerencia_b, motivo="Res. 1/2026", fecha=date(2026, 12, 1),
        )

        self.direccion.refresh_from_db()
        self.assertTrue(self.direccion.activo)
        self.assertEqual(resultado.unidades_que_siguen_activas[0][0], self.direccion)

    def test_reestructurar_rechaza_destino_inactivo_o_entre_los_origenes(self):
        from personalizador.organigrama import reestructurar_oficinas

        with self.assertRaises(ValidationError):
            reestructurar_oficinas([self.oficina_direccion], self.oficina_direccion, motivo="x", fecha=date.today())
        self.oficina_gerencia_b.activo = False
        self.oficina_gerencia_b.save()
        with self.assertRaises(ValidationError):
            reestructurar_oficinas([self.oficina_direccion], self.oficina_gerencia_b, motivo="x", fecha=date.today())

    def test_accion_del_admin(self):
        from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME

        agente = self._agente(30000001, oficina=self.oficina_departamento)
        UserModel.objects.create_superuser(username="admin_org", password="pass1234!")
        self.client.login(username="admin_org", password="pass1234!")
        url = reverse("admin:personalizador_oficina_changelist")
        datos = {"action": "reestructurar_oficinas", ACTION_CHECKBOX_NAME: [self.oficina_departamento.pk]}

        preview = self.client.post(url, datos)
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, str(agente))

        respuesta = self.client.post(url, {
            **datos, "aplicar": "1", "destino": self.oficina_gerencia_b.pk,
            "motivo": "Resolución 99/2026", "fecha": "2026-12-01", "dar_de_baja_unidades": "on",
        })
        self.assertRedirects(respuesta, url)
        agente.refresh_from_db()
        self.assertEqual(agente.oficina, self.oficina_gerencia_b)


class BajaDesdeFormularioTest(TestCase):
    """El campo Activa de los formularios de unidades (fuera del admin)."""

    def setUp(self):
        from personalizador.models import Direccion, Directorio, Gerencia

        self.directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(gerencia_directorio=self.directorio, gerencia_nombre="Gerencia", gerencia_cuof="G-1")
        self.Direccion = Direccion
        UserModel.objects.create_superuser(username="admin_form", password="pass1234!")
        self.client.login(username="admin_form", password="pass1234!")
        self.url = reverse("personalizador:update-gerencia", args=[self.gerencia.pk])
        self.datos = {"gerencia_directorio": self.directorio.pk, "gerencia_nombre": "Gerencia", "gerencia_cuof": "G-1"}

    def test_el_formulario_muestra_activa(self):
        self.assertContains(self.client.get(self.url), 'name="activo"')

    def test_desmarcar_activa_da_de_baja(self):
        respuesta = self.client.post(self.url, self.datos)
        self.assertEqual(respuesta.status_code, 302)
        self.gerencia.refresh_from_db()
        self.assertFalse(self.gerencia.activo)
        self.assertEqual(self.gerencia.fecha_baja, date.today())

    def test_no_da_de_baja_con_dependientes_activos(self):
        self.Direccion.objects.create(direccion_gerencia=self.gerencia, direccion_nombre="Direccion", direccion_cuof="DI-1")
        respuesta = self.client.post(self.url, self.datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "No se puede dar de baja")
        self.gerencia.refresh_from_db()
        self.assertTrue(self.gerencia.activo)


class DesignacionAutoridadTest(TestCase):
    """Alta automatica de la Oficina de cada unidad y designaciones de autoridad."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(gerencia_directorio=self.directorio, gerencia_nombre="Gerencia", gerencia_cuof="G-1")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.Departamento = Departamento
        self.oficina_gerencia = self.gerencia.oficina_principal()
        self.oficina_direccion = self.direccion.oficina_principal()

    def _agente(self, dni, apellido, oficina):
        return Agente.objects.create(
            agente_nombres="Ana", agente_apellidos=apellido, sexo=self.genero,
            dni=dni, cuil=f"27{dni}4", oficina=oficina,
        )

    def _designar(self, agente, caracter="TIT", desde=date(2026, 1, 1), unidad=None):
        from personalizador.organigrama import designar_autoridad

        return designar_autoridad(unidad or self.direccion, agente, caracter=caracter, desde=desde)

    # --- Oficina automatica ---

    def test_crear_unidad_crea_su_oficina(self):
        departamento = self.Departamento.objects.create(
            departamento_direccion=self.direccion, departamento_nombre="Nuevo", departamento_cuof="DE-9",
        )
        oficinas = departamento.oficinas_propias()
        self.assertEqual(oficinas.count(), 1)
        self.assertEqual(oficinas.get().cargo_gerencia, self.gerencia)

        departamento.departamento_nombre = "Renombrado"
        departamento.save()
        self.assertEqual(departamento.oficinas_propias().count(), 1)

    # --- designaciones ---

    def test_designar_actualiza_la_autoridad_de_la_unidad(self):
        agente = self._agente(30000001, "Gomez", self.oficina_direccion)
        designacion = self._designar(agente)

        self.direccion.refresh_from_db()
        self.assertEqual(self.direccion.direccion_autoridad_a_cargo_fk, agente)
        self.assertEqual(self.direccion.direccion_autoridad_a_cargo, "Gomez, Ana")
        self.assertEqual(self.direccion.designacion_vigente(), designacion)
        self.assertEqual(designacion.unidad, self.direccion)

    def test_nueva_designacion_cierra_la_anterior_y_autoridad_en_fecha(self):
        primera = self._agente(30000001, "Gomez", self.oficina_direccion)
        segunda = self._agente(30000002, "Lopez", self.oficina_direccion)
        anterior = self._designar(primera, desde=date(2026, 1, 1))
        self._designar(segunda, desde=date(2026, 6, 1))

        anterior.refresh_from_db()
        self.assertEqual(anterior.designacion_hasta, date(2026, 5, 31))
        self.assertEqual(self.direccion.autoridad_en(date(2026, 3, 1)), primera)
        self.assertEqual(self.direccion.autoridad_en(date(2026, 6, 1)), segunda)
        self.assertIsNone(self.direccion.autoridad_en(date(2025, 12, 31)))

    def test_designacion_anterior_a_la_vigente_se_rechaza(self):
        primera = self._agente(30000001, "Gomez", self.oficina_direccion)
        segunda = self._agente(30000002, "Lopez", self.oficina_direccion)
        self._designar(primera, desde=date(2026, 6, 1))
        with self.assertRaises(ValidationError):
            self._designar(segunda, desde=date(2026, 6, 1))

    def test_no_se_designa_un_agente_inactivo(self):
        agente = self._agente(30000001, "Gomez", self.oficina_direccion)
        agente.activo = False
        agente.save()
        with self.assertRaises(ValidationError):
            self._designar(agente)

    def test_interino_de_otra_oficina_recibe_designacion_temporal_y_la_pierde_al_ser_reemplazado(self):
        interino = self._agente(30000001, "Gomez", self.oficina_gerencia)
        self._designar(interino, caracter="INT", desde=date(2026, 1, 1))
        interino.refresh_from_db()
        self.assertEqual(interino.cargo_interno, self.oficina_direccion)

        titular = self._agente(30000002, "Lopez", self.oficina_direccion)
        self._designar(titular, desde=date(2026, 6, 1))
        interino.refresh_from_db()
        titular.refresh_from_db()
        self.assertIsNone(interino.cargo_interno)
        self.assertIsNone(titular.cargo_interno)

    def test_interino_de_la_misma_oficina_no_recibe_designacion_temporal(self):
        agente = self._agente(30000001, "Gomez", self.oficina_direccion)
        self._designar(agente, caracter="ACA")
        agente.refresh_from_db()
        self.assertIsNone(agente.cargo_interno)

    def test_admin_alta_de_designacion(self):
        agente = self._agente(30000001, "Gomez", self.oficina_direccion)
        UserModel.objects.create_superuser(username="admin_desig", password="pass1234!")
        self.client.login(username="admin_desig", password="pass1234!")
        respuesta = self.client.post(reverse("admin:personalizador_designacionautoridad_add"), {
            "designacion_gerencia": self.gerencia.pk, "designacion_agente": agente.pk,
            "designacion_caracter": "TIT", "designacion_desde": "2026-01-01", "designacion_observaciones": "",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.gerencia.refresh_from_db()
        self.assertEqual(self.gerencia.gerencia_autoridad_a_cargo_fk, agente)

    def test_admin_rechaza_designacion_sin_unidad(self):
        agente = self._agente(30000001, "Gomez", self.oficina_direccion)
        UserModel.objects.create_superuser(username="admin_desig", password="pass1234!")
        self.client.login(username="admin_desig", password="pass1234!")
        respuesta = self.client.post(reverse("admin:personalizador_designacionautoridad_add"), {
            "designacion_agente": agente.pk, "designacion_caracter": "TIT",
            "designacion_desde": "2026-01-01", "designacion_observaciones": "",
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Elija exactamente una unidad")

    def test_formulario_de_unidad_muestra_la_autoridad_sin_editarla(self):
        agente = self._agente(30000001, "Gomez", self.oficina_direccion)
        self._designar(agente, unidad=self.gerencia)
        UserModel.objects.create_superuser(username="admin_desig", password="pass1234!")
        self.client.login(username="admin_desig", password="pass1234!")
        respuesta = self.client.get(reverse("personalizador:update-gerencia", args=[self.gerencia.pk]))
        self.assertNotContains(respuesta, 'name="gerencia_autoridad_a_cargo_fk"')
        self.assertContains(respuesta, agente.agente_nombreyapellido)


class OrganigramaEditorTest(TestCase):
    """Arbol del organigrama y panel de cada unidad (vista de edicion, solo lectura)."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia, Oficina
        from personalizador.organigrama import designar_autoridad

        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(gerencia_directorio=self.directorio, gerencia_nombre="Gerencia Operativa", gerencia_cuof="G-1")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia, direccion_nombre="Certificaciones", direccion_cuof="DI-1")
        self.departamento = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Certificados", departamento_cuof="DE-1")
        self.cerrado = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Cerrado", departamento_cuof="DE-2")
        self.cerrado.activo = False
        self.cerrado.save()
        self.duplicada = Oficina.objects.create(cargo_gerencia=self.gerencia)

        def agente(dni, apellido, oficina, **kwargs):
            return Agente.objects.create(
                agente_nombres="Ana", agente_apellidos=apellido, sexo=genero,
                dni=dni, cuil=f"27{dni}4", oficina=oficina, **kwargs,
            )
        self.jefa = agente(30000001, "Gomez", self.direccion.oficina_principal())
        agente(30000002, "Lopez", self.departamento.oficina_principal())
        agente(30000003, "Diaz", self.departamento.oficina_principal())
        agente(30000004, "Retirado", self.departamento.oficina_principal(), activo=False, jubilado=True)
        designar_autoridad(self.direccion, self.jefa, caracter="TIT", desde=date(2026, 1, 1))

        self.user = UserModel.objects.create_user(username="org_user", password="pass1234!")
        self.user.user_permissions.add(Permission.objects.get(codename="view_directorio", content_type__app_label="personalizador"))
        self.client.login(username="org_user", password="pass1234!")

    def _nodos(self, raices):
        for nodo in raices:
            yield nodo
            yield from self._nodos(nodo.hijos)

    def test_arbol_estructura_conteos_y_duplicados(self):
        from personalizador.organigrama import arbol_organigrama

        raices = arbol_organigrama()
        self.assertEqual([n.unidad for n in raices], [self.directorio])
        nodos = {n.clave: n for n in self._nodos(raices)}
        direccion = nodos[f"direccion-{self.direccion.pk}"]
        self.assertEqual([h.unidad for h in direccion.hijos], [self.departamento])
        self.assertEqual((direccion.agentes, direccion.agentes_total), (1, 3))
        self.assertEqual(direccion.autoridad, self.jefa)
        self.assertEqual(nodos[f"gerencia-{self.gerencia.pk}"].oficinas, 2)
        self.assertNotIn(f"departamento-{self.cerrado.pk}", nodos)

    def test_arbol_con_bajas_y_cantidad_fija_de_consultas(self):
        from personalizador.organigrama import arbol_organigrama

        with self.assertNumQueries(6):
            nodos = {n.clave for n in self._nodos(arbol_organigrama(incluir_bajas=True))}
        self.assertIn(f"departamento-{self.cerrado.pk}", nodos)

    def test_arbol_muestra_cuof_y_ungi(self):
        self.direccion.direccion_ungi = "4321"
        self.direccion.save()
        html = self.client.get(reverse("personalizador:organigrama-editar")).content.decode()
        self.assertIn('<span title="CUOF">DI-1</span> · <span title="UNGI">UNGI 4321</span>', html)
        self.assertIn('<span title="CUOF">DE-1</span></span>', html)  # sin UNGI no se agrega nada
        self.assertIn("certificaciones di-1 4321 ", html)  # el buscador también encuentra por UNGI

    def test_pagina_del_editor(self):
        respuesta = self.client.get(reverse("personalizador:organigrama-editar"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Certificaciones")
        self.assertContains(respuesta, self.jefa.agente_nombreyapellido)
        self.assertNotContains(respuesta, "Cerrado")
        self.assertContains(self.client.get(reverse("personalizador:organigrama-editar"), {"bajas": "1"}), "Cerrado")

    def test_panel_de_unidad(self):
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, self.jefa.agente_nombreyapellido)
        self.assertContains(respuesta, "Certificados")      # dependiente activo
        self.assertContains(respuesta, "Cerrado")           # dependiente de baja, marcado
        self.assertContains(respuesta, "Gerencia Operativa")  # de quien depende
        self.assertNotContains(respuesta, "Editar datos")   # sin permiso de cambio

    def test_panel_muestra_agentes_y_advertencia_de_duplicado(self):
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["departamento", self.departamento.pk]))
        self.assertContains(respuesta, "Lopez, Ana")
        self.assertNotContains(respuesta, "Retirado")
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["gerencia", self.gerencia.pk]))
        self.assertContains(respuesta, "debería tener una sola")

    def test_panel_con_permiso_de_edicion_muestra_el_link(self):
        self.user.user_permissions.add(Permission.objects.get(codename="change_direccion", content_type__app_label="personalizador"))
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion.pk]))
        self.assertContains(respuesta, reverse("personalizador:organigrama-editar-datos", args=["direccion", self.direccion.pk]))

    def test_panel_de_unidad_inexistente(self):
        self.assertEqual(self.client.get(reverse("personalizador:organigrama-unidad", args=["oficina", 1])).status_code, 404)
        self.assertEqual(self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", 99999])).status_code, 404)

    def test_requiere_permiso(self):
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(reverse("personalizador:organigrama-editar")).status_code, 403)


class OrganigramaAccionesTest(TestCase):
    """Acciones del panel del organigrama: editar datos, agregar dependiente, cambiar de
    dependencia, dar de baja y reactivar."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia_a = Gerencia.objects.create(gerencia_directorio=self.directorio, gerencia_nombre="Gerencia A", gerencia_cuof="G-A")
        self.gerencia_b = Gerencia.objects.create(gerencia_directorio=self.directorio, gerencia_nombre="Gerencia B", gerencia_cuof="G-B")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia_a, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.departamento = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Departamento", departamento_cuof="DE-1")
        self.Departamento = Departamento

        self.user = UserModel.objects.create_user(username="org_admin", password="pass1234!")
        for codename in ("view_directorio", "change_direccion", "change_departamento", "add_departamento"):
            self.user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        self.client.login(username="org_admin", password="pass1234!")

    def _agente(self, oficina):
        return Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez", sexo=self.genero,
            dni=30000001, cuil="27300000014", oficina=oficina,
        )

    def _url(self, nombre, unidad):
        return reverse(f"personalizador:organigrama-{nombre}", args=[unidad.NIVEL, unidad.pk])

    # --- servicios ---

    def test_crear_dependiente(self):
        from personalizador.organigrama import crear_dependiente

        nuevo = crear_dependiente(self.direccion, "departamento", nombre="Nuevo", cuof="DE-9")
        self.assertEqual(nuevo.departamento_direccion, self.direccion)
        self.assertEqual(nuevo.departamento_gerencia, self.gerencia_a)
        self.assertEqual(nuevo.oficina_principal().cargo_gerencia, self.gerencia_a)
        with self.assertRaises(ValidationError):
            crear_dependiente(self.direccion, "gerencia", nombre="X", cuof="X")

    def test_mover_departamento_directo_a_una_gerencia(self):
        from personalizador.organigrama import mover_unidad

        agente = self._agente(self.departamento.oficina_principal())
        mover_unidad(self.departamento, self.gerencia_b, motivo="Res. 5/2026")

        self.departamento.refresh_from_db()
        self.assertIsNone(self.departamento.departamento_direccion)
        self.assertEqual(self.departamento.departamento_gerencia, self.gerencia_b)
        oficina = self.departamento.oficina_principal()
        self.assertEqual((oficina.cargo_gerencia, oficina.cargo_direccion), (self.gerencia_b, None))
        self.assertEqual(agente.oficina.pk, oficina.pk)
        self.assertEqual(self.departamento.departamento_history.first().history_change_reason, "Res. 5/2026")

    def test_mover_rechaza_mismo_padre_o_nivel_invalido(self):
        from personalizador.organigrama import mover_unidad

        with self.assertRaises(ValidationError):
            mover_unidad(self.departamento, self.direccion)
        with self.assertRaises(ValidationError):
            mover_unidad(self.direccion, self.departamento)

    def test_baja_y_reactivacion(self):
        from personalizador.organigrama import dar_de_baja, reactivar

        agente = self._agente(self.departamento.oficina_principal())
        with self.assertRaises(ValidationError):
            dar_de_baja(self.departamento, fecha=date(2026, 12, 1))
        self.departamento.refresh_from_db()
        self.assertTrue(self.departamento.activo)

        agente.oficina = self.direccion.oficina_principal()
        agente.save()
        dar_de_baja(self.departamento, fecha=date(2026, 12, 1))
        self.assertIsNone(self.departamento.oficina_principal())

        reactivar(self.departamento)
        self.departamento.refresh_from_db()
        self.assertTrue(self.departamento.activo)
        self.assertIsNotNone(self.departamento.oficina_principal())

    def test_no_se_reactiva_bajo_un_padre_de_baja(self):
        from personalizador.organigrama import dar_de_baja, reactivar

        dar_de_baja(self.departamento, fecha=date(2026, 12, 1))
        dar_de_baja(self.direccion, fecha=date(2026, 12, 1))
        with self.assertRaises(ValidationError):
            reactivar(self.departamento)

    # --- vistas ---

    def test_panel_muestra_acciones_segun_permisos(self):
        respuesta = self.client.get(self._url("unidad", self.direccion))
        for texto in ("Editar datos", "Agregar dependiente", "Cambiar dependencia", "Dar de baja"):
            self.assertContains(respuesta, texto)
        respuesta = self.client.get(self._url("unidad", self.gerencia_a))  # sin change_gerencia
        self.assertNotContains(respuesta, "Editar datos")
        self.assertNotContains(respuesta, "Cambiar dependencia")

    def test_editar_datos(self):
        url = self._url("editar-datos", self.direccion)
        self.assertContains(self.client.get(url), 'name="direccion_nombre"')
        respuesta = self.client.post(url, {"direccion_nombre": "Direccion Nueva", "direccion_cuof": "DI-1", "direccion_ungi": ""})
        self.assertContains(respuesta, "Datos guardados")
        self.assertIn("organigramaCambiado", respuesta["HX-Trigger"])
        self.direccion.refresh_from_db()
        self.assertEqual(self.direccion.direccion_nombre, "Direccion Nueva")

    def test_editar_datos_sin_permiso(self):
        self.assertEqual(self.client.get(self._url("editar-datos", self.gerencia_a)).status_code, 403)

    def test_agregar_dependiente(self):
        url = self._url("agregar", self.direccion)
        respuesta = self.client.post(url, {"nivel": "departamento", "nombre": "Mesa de Entradas", "cuof": "DE-7", "ungi": ""})
        self.assertContains(respuesta, "Creada, dependiente de Direccion")
        self.assertTrue(self.Departamento.objects.filter(departamento_nombre="Mesa de Entradas", departamento_direccion=self.direccion).exists())

    def test_agregar_solo_ofrece_niveles_permitidos(self):
        respuesta = self.client.get(self._url("agregar", self.gerencia_a))
        self.assertContains(respuesta, 'value="departamento"')
        self.assertNotContains(respuesta, 'value="direccion"')  # sin add_direccion

    def test_mover_desde_el_panel(self):
        url = self._url("mover", self.departamento)
        self.assertContains(self.client.get(url), "Hoy depende de")
        respuesta = self.client.post(url, {"nuevo_padre": f"gerencia-{self.gerencia_b.pk}", "motivo": ""})
        self.assertContains(respuesta, "Ahora depende de Gerencia B")
        self.departamento.refresh_from_db()
        self.assertEqual(self.departamento.departamento_gerencia, self.gerencia_b)

    def test_mover_con_destino_preelegido_por_arrastre(self):
        respuesta = self.client.get(self._url("mover", self.departamento), {"nuevo_padre": f"gerencia-{self.gerencia_b.pk}"})
        self.assertRegex(respuesta.content.decode(), rf'<option value="gerencia-{self.gerencia_b.pk}"[^>]*selected')

    def test_nodos_arrastrables_solo_si_puede_editar(self):
        respuesta = self.client.get(reverse("personalizador:organigrama-arbol"))
        html = respuesta.content.decode()
        self.assertContains(respuesta, self._url("mover", self.departamento))
        self.assertNotContains(respuesta, reverse("personalizador:organigrama-mover", args=["directorio", self.directorio.pk]))
        self.assertEqual(html.count('draggable="true"'), 4)  # 2 gerencias, la dirección y el departamento

        self.departamento.activo = False
        self.departamento.fecha_baja = date(2026, 12, 1)
        self.departamento.save()
        html = self.client.get(reverse("personalizador:organigrama-arbol"), {"bajas": "1"}).content.decode()
        self.assertEqual(html.count('draggable="true"'), 3)  # la unidad de baja no se arrastra

        solo_lectura = UserModel.objects.create_user(username="org_lector", password="pass1234!")
        solo_lectura.user_permissions.add(Permission.objects.get(codename="view_directorio", content_type__app_label="personalizador"))
        self.client.login(username="org_lector", password="pass1234!")
        respuesta = self.client.get(reverse("personalizador:organigrama-arbol"))
        self.assertNotContains(respuesta, 'draggable="true"')
        self.assertNotContains(respuesta, "data-url-mover")
        self.assertNotContains(self.client.get(reverse("personalizador:organigrama-editar")), "Podés arrastrar")

    def test_baja_bloqueada_muestra_motivos_y_no_guarda(self):
        self._agente(self.departamento.oficina_principal())
        url = self._url("baja", self.departamento)
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Todavía no se puede dar de baja")
        self.assertNotContains(respuesta, 'type="submit"')
        self.client.post(url, {"fecha": "2026-12-01", "motivo": ""})
        self.departamento.refresh_from_db()
        self.assertTrue(self.departamento.activo)

    def test_baja_y_reactivacion_desde_el_panel(self):
        respuesta = self.client.post(self._url("baja", self.departamento), {"fecha": "2026-12-01", "motivo": "Res. 9/2026"})
        self.assertContains(respuesta, "Unidad dada de baja")
        self.assertContains(respuesta, "Reactivar")
        respuesta = self.client.post(self._url("reactivar", self.departamento), {"motivo": ""})
        self.assertContains(respuesta, "Unidad reactivada")
        self.departamento.refresh_from_db()
        self.assertTrue(self.departamento.activo)

    def test_fragmento_del_arbol(self):
        respuesta = self.client.get(reverse("personalizador:organigrama-arbol"))
        self.assertContains(respuesta, f'data-clave="departamento-{self.departamento.pk}"')


class OrganigramaDesignacionesPanelTest(TestCase):
    """Designar autoridad y corregir el instrumento de una designacion desde el panel."""

    def setUp(self):
        from personalizador.models import Direccion, Directorio, Gerencia
        from secretariador.models import InstrumentosLegalesResoluciones

        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia", gerencia_cuof="G-1")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.de_la_direccion = Agente.objects.create(
            agente_nombres="Ana", agente_apellidos="Gomez", sexo=genero, dni=30000001, cuil="27300000014",
            oficina=self.direccion.oficina_principal(),
        )
        self.de_la_gerencia = Agente.objects.create(
            agente_nombres="Luis", agente_apellidos="Lopez", sexo=genero, dni=30000002, cuil="20300000024",
            oficina=self.gerencia.oficina_principal(),
        )
        self.resolucion = InstrumentosLegalesResoluciones.objects.create(
            instrumentolegalresoluciones_tipo="P", instrumentolegalresoluciones_numero=38,
            instrumentolegalresoluciones_ano="2026",
        )
        self.user = UserModel.objects.create_user(username="org_rrhh", password="pass1234!")
        for codename in ("view_directorio", "add_designacionautoridad", "change_designacionautoridad"):
            self.user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        self.client.login(username="org_rrhh", password="pass1234!")
        self.url = reverse("personalizador:organigrama-designar", args=["direccion", self.direccion.pk])

    def test_panel_muestra_designar_y_corregir(self):
        from personalizador.organigrama import designar_autoridad

        designacion = designar_autoridad(self.direccion, self.de_la_direccion, caracter="TIT", desde=date(2026, 1, 1))
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion.pk]))
        self.assertContains(respuesta, self.url)
        self.assertContains(respuesta, "sin instrumento")
        self.assertContains(respuesta, reverse("personalizador:organigrama-instrumento-designacion", args=[designacion.pk]))

    def test_designar_titular(self):
        self.assertContains(self.client.get(self.url), 'name="agente"')
        respuesta = self.client.post(self.url, {
            "agente": self.de_la_direccion.pk, "caracter": "TIT", "desde": "2026-03-01",
            "resolucion": self.resolucion.pk, "decreto": "", "observaciones": "",
        })
        self.assertContains(respuesta, "queda a cargo desde 01/03/2026")
        self.assertIn("organigramaCambiado", respuesta["HX-Trigger"])
        self.direccion.refresh_from_db()
        self.assertEqual(self.direccion.direccion_autoridad_a_cargo_fk, self.de_la_direccion)
        self.assertEqual(self.direccion.designacion_vigente().designacion_resolucion, self.resolucion)

    def test_designar_interino_de_otra_oficina_avisa_la_designacion_temporal(self):
        respuesta = self.client.post(self.url, {
            "agente": self.de_la_gerencia.pk, "caracter": "INT", "desde": "2026-03-01",
            "resolucion": "", "decreto": "", "observaciones": "",
        })
        self.assertContains(respuesta, "Se le cargó la designación temporal")
        self.de_la_gerencia.refresh_from_db()
        self.assertEqual(self.de_la_gerencia.cargo_interno, self.direccion.oficina_principal())

    def test_designar_con_fecha_anterior_a_la_vigente_muestra_el_error(self):
        from personalizador.organigrama import designar_autoridad

        designar_autoridad(self.direccion, self.de_la_direccion, caracter="TIT", desde=date(2026, 6, 1))
        respuesta = self.client.post(self.url, {
            "agente": self.de_la_gerencia.pk, "caracter": "TIT", "desde": "2026-05-01",
            "resolucion": "", "decreto": "", "observaciones": "",
        })
        self.assertContains(respuesta, "la nueva tiene que ser posterior")
        self.direccion.refresh_from_db()
        self.assertEqual(self.direccion.direccion_autoridad_a_cargo_fk, self.de_la_direccion)

    def test_designar_requiere_permiso(self):
        self.user.user_permissions.remove(Permission.objects.get(codename="add_designacionautoridad", content_type__app_label="personalizador"))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion.pk]))
        self.assertNotContains(respuesta, self.url)

    def test_cargar_instrumento_de_una_designacion(self):
        from personalizador.organigrama import designar_autoridad

        designacion = designar_autoridad(self.direccion, self.de_la_direccion, caracter="TIT", desde=date(2026, 1, 1))
        url = reverse("personalizador:organigrama-instrumento-designacion", args=[designacion.pk])
        respuesta = self.client.post(url, {"designacion_resolucion": self.resolucion.pk, "designacion_decreto": "", "designacion_observaciones": "Firmada"})
        self.assertContains(respuesta, "Instrumento guardado")
        designacion.refresh_from_db()
        self.assertEqual(designacion.designacion_resolucion, self.resolucion)
        self.assertEqual(designacion.designacion_observaciones, "Firmada")

    def test_editor_incluye_los_scripts_de_select2(self):
        respuesta = self.client.get(reverse("personalizador:organigrama-editar"))
        self.assertContains(respuesta, "django_select2")


class OrganigramaReestructuracionPanelTest(TestCase):
    """Trasladar agentes y reestructurar (fusionar) unidades desde el panel."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia", gerencia_cuof="G-1")
        self.direccion_a = Direccion.objects.create(direccion_gerencia=self.gerencia, direccion_nombre="Direccion A", direccion_cuof="DI-A")
        self.direccion_b = Direccion.objects.create(direccion_gerencia=self.gerencia, direccion_nombre="Direccion B", direccion_cuof="DI-B")
        self.Departamento = Departamento
        self.dni = 30000000

        self.user = UserModel.objects.create_user(username="org_rrhh2", password="pass1234!")
        for codename in ("view_directorio", "change_agente", "change_direccion"):
            self.user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        self.client.login(username="org_rrhh2", password="pass1234!")

    def _agente(self, unidad, **kwargs):
        self.dni += 1
        return Agente.objects.create(
            agente_nombres="Ana", agente_apellidos=f"Perez {self.dni}", sexo=self.genero,
            dni=self.dni, cuil=f"27{self.dni}4", oficina=unidad.oficina_principal(), **kwargs,
        )

    # --- servicios ---

    def test_mover_agentes(self):
        from personalizador.organigrama import mover_agentes

        agente = self._agente(self.direccion_a, cargo_interno=self.direccion_b.oficina_principal())
        movidos = mover_agentes([agente], self.direccion_b, motivo="Nota 12/2026")
        agente.refresh_from_db()
        self.assertEqual(movidos, [agente])
        self.assertEqual(agente.oficina, self.direccion_b.oficina_principal())
        self.assertIsNone(agente.cargo_interno)
        self.assertEqual(agente.agente_history.first().history_change_reason, "Nota 12/2026")

    def test_mover_agentes_a_unidad_de_baja_se_rechaza(self):
        from personalizador.organigrama import dar_de_baja, mover_agentes

        agente = self._agente(self.direccion_a)
        dar_de_baja(self.direccion_b, fecha=date(2026, 12, 1))
        with self.assertRaises(ValidationError):
            mover_agentes([agente], self.direccion_b)

    def test_reestructurar_unidad_fusiona_y_cierra_la_autoridad(self):
        from personalizador.organigrama import designar_autoridad, reestructurar_unidad

        agente = self._agente(self.direccion_a)
        interino = self._agente(self.gerencia)
        designar_autoridad(self.direccion_a, interino, caracter="INT", desde=date(2026, 1, 1))

        resultado = reestructurar_unidad(self.direccion_a, self.direccion_b, motivo="Res. 77/2026", fecha=date(2026, 12, 1))

        agente.refresh_from_db()
        interino.refresh_from_db()
        self.direccion_a.refresh_from_db()
        self.assertEqual(agente.oficina, self.direccion_b.oficina_principal())
        self.assertIsNone(interino.cargo_interno)  # se cerro su designacion, no pasa al destino
        self.assertFalse(self.direccion_a.activo)
        self.assertIsNone(self.direccion_a.designacion_vigente())
        self.assertEqual(self.direccion_a.designaciones().first().designacion_hasta, date(2026, 12, 1))
        self.assertEqual(resultado.unidades_dadas_de_baja, [self.direccion_a])

    def test_reestructurar_con_dependientes_deja_la_unidad_activa_con_su_autoridad(self):
        from personalizador.organigrama import designar_autoridad, reestructurar_unidad

        self.Departamento.objects.create(departamento_direccion=self.direccion_a, departamento_nombre="Depto", departamento_cuof="DE-1")
        jefe = self._agente(self.direccion_a)
        designar_autoridad(self.direccion_a, jefe, caracter="TIT", desde=date(2026, 1, 1))

        resultado = reestructurar_unidad(self.direccion_a, self.direccion_b, motivo="Res. 78/2026", fecha=date(2026, 12, 1))

        self.direccion_a.refresh_from_db()
        self.assertTrue(self.direccion_a.activo)
        self.assertEqual(self.direccion_a.designacion_vigente().designacion_agente, jefe)
        self.assertEqual(resultado.unidades_que_siguen_activas[0][0], self.direccion_a)

    def test_reestructurar_hacia_su_propia_rama_se_rechaza(self):
        from personalizador.organigrama import reestructurar_unidad

        departamento = self.Departamento.objects.create(departamento_direccion=self.direccion_a, departamento_nombre="Depto", departamento_cuof="DE-1")
        with self.assertRaises(ValidationError):
            reestructurar_unidad(self.direccion_a, departamento, motivo="x", fecha=date(2026, 12, 1))

    def test_dar_de_baja_cierra_la_designacion_del_interino(self):
        from personalizador.organigrama import dar_de_baja, designar_autoridad

        interino = self._agente(self.gerencia)
        designar_autoridad(self.direccion_b, interino, caracter="INT", desde=date(2026, 1, 1))
        dar_de_baja(self.direccion_b, fecha=date(2026, 12, 1))  # su designacion temporal no bloquea
        interino.refresh_from_db()
        self.assertIsNone(interino.cargo_interno)
        self.assertIsNone(self.direccion_b.designacion_vigente())

    # --- vistas ---

    def test_panel_con_casillas_y_botones(self):
        agente = self._agente(self.direccion_a)
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion_a.pk]))
        self.assertContains(respuesta, f'name="agentes" value="{agente.pk}"')
        self.assertContains(respuesta, "Trasladar marcados")
        self.assertContains(respuesta, "Reestructurar / fusionar")

    def test_trasladar_agentes_desde_el_panel(self):
        agente = self._agente(self.direccion_a)
        url = reverse("personalizador:organigrama-mover-agentes", args=["direccion", self.direccion_a.pk])
        self.assertContains(self.client.get(url, {"agentes": [agente.pk]}), agente.agente_apellidos)
        respuesta = self.client.post(url, {"agentes": [agente.pk], "destino": f"direccion-{self.direccion_b.pk}", "motivo": ""})
        self.assertContains(respuesta, "1 agente(s) trasladado(s) a Direccion B")
        agente.refresh_from_db()
        self.assertEqual(agente.oficina, self.direccion_b.oficina_principal())

    def test_trasladar_con_destino_preelegido_por_arrastre(self):
        agentes = [self._agente(self.direccion_a), self._agente(self.direccion_a)]
        url = reverse("personalizador:organigrama-mover-agentes", args=["direccion", self.direccion_a.pk])
        respuesta = self.client.get(url, {"agentes": [a.pk for a in agentes], "destino": f"direccion-{self.direccion_b.pk}"})
        html = respuesta.content.decode()
        for agente in agentes:
            self.assertIn(agente.agente_apellidos, html)
        self.assertRegex(html, rf'<option value="direccion-{self.direccion_b.pk}"[^>]*selected')

    def test_agentes_del_panel_arrastrables(self):
        agente = self._agente(self.direccion_a)
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion_a.pk]))
        self.assertContains(respuesta, f'draggable="true" data-agente="{agente.pk}"')
        self.assertContains(respuesta, 'data-url-mover="' + reverse("personalizador:organigrama-mover-agentes", args=["direccion", self.direccion_a.pk]))

    def test_trasladar_sin_marcar_agentes(self):
        url = reverse("personalizador:organigrama-mover-agentes", args=["direccion", self.direccion_a.pk])
        respuesta = self.client.post(url, {"destino": f"direccion-{self.direccion_b.pk}", "motivo": ""})
        self.assertContains(respuesta, "Elegí al menos un agente")

    def test_reestructurar_desde_el_panel(self):
        agente = self._agente(self.direccion_a)
        url = reverse("personalizador:organigrama-reestructurar", args=["direccion", self.direccion_a.pk])
        vista_previa = self.client.get(url)
        self.assertContains(vista_previa, agente.agente_apellidos)
        self.assertNotContains(vista_previa, f'value="direccion-{self.direccion_a.pk}"')
        respuesta = self.client.post(url, {"destino": f"direccion-{self.direccion_b.pk}", "motivo": "Res. 79/2026", "fecha": "2026-12-01"})
        self.assertContains(respuesta, "Direccion A absorbida por Direccion B")
        self.assertIn(f"direccion-{self.direccion_b.pk}", respuesta["HX-Trigger"])
        self.direccion_a.refresh_from_db()
        self.assertFalse(self.direccion_a.activo)

    def test_permisos(self):
        self.user.user_permissions.remove(Permission.objects.get(codename="change_agente", content_type__app_label="personalizador"))
        self.assertEqual(self.client.get(reverse("personalizador:organigrama-reestructurar", args=["direccion", self.direccion_a.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("personalizador:organigrama-mover-agentes", args=["direccion", self.direccion_a.pk])).status_code, 403)
        self._agente(self.direccion_a)
        respuesta = self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion_a.pk]))
        self.assertNotContains(respuesta, 'name="agentes"')


class AutoridadEnFechaTest(TestCase):
    """autoridad_en(fecha): designaciones por fecha y la regla de las importadas."""

    def setUp(self):
        from personalizador.models import Directorio, Gerencia

        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia", gerencia_cuof="G-1")
        self.agente = Agente.objects.create(agente_nombres="Ana", agente_apellidos="Gomez", sexo=genero, dni=30000001, cuil="27300000014")

    def test_importada_cubre_fechas_anteriores(self):
        from personalizador.models import DesignacionAutoridad

        DesignacionAutoridad.objects.create(
            designacion_gerencia=self.gerencia, designacion_agente=self.agente,
            designacion_desde=date(2026, 6, 22), designacion_importada=True,
        )
        self.assertEqual(self.gerencia.autoridad_en(date(2020, 1, 1)), self.agente)

    def test_designacion_comun_no_cubre_fechas_anteriores(self):
        from personalizador.organigrama import designar_autoridad

        designar_autoridad(self.gerencia, self.agente, caracter="TIT", desde=date(2026, 6, 22))
        self.assertIsNone(self.gerencia.autoridad_en(date(2020, 1, 1)))


class OrganigramaHistorialTest(TestCase):
    """Linea de tiempo de una unidad en el panel del organigrama."""

    def setUp(self):
        from personalizador.models import Direccion, Directorio, Gerencia

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia_a = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia A", gerencia_cuof="G-A")
        self.gerencia_b = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia B", gerencia_cuof="G-B")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia_a, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.dni = 31000000

        self.user = UserModel.objects.create_user(username="org_historial", password="pass1234!")
        self.user.user_permissions.add(Permission.objects.get(codename="view_directorio", content_type__app_label="personalizador"))
        self.client.login(username="org_historial", password="pass1234!")

    def _agente(self, unidad, apellido):
        self.dni += 1
        return Agente.objects.create(
            agente_nombres="Ana", agente_apellidos=apellido, sexo=self.genero,
            dni=self.dni, cuil=f"27{self.dni}4", oficina=unidad.oficina_principal(),
        )

    def _titulos(self, unidad):
        from personalizador.organigrama import historial_unidad

        return [e.titulo for e in historial_unidad(unidad)]

    def test_cambios_propios_y_designaciones(self):
        from personalizador.organigrama import designar_autoridad, mover_unidad

        jefa = self._agente(self.direccion, "Gomez")
        jefe = self._agente(self.direccion, "Paz")
        designar_autoridad(self.direccion, jefa, caracter="TIT", desde=date(2026, 1, 1))
        designar_autoridad(self.direccion, jefe, caracter="INT", desde=date(2026, 3, 1))
        mover_unidad(self.direccion, self.gerencia_b, motivo="Res. 10/2026")
        self.direccion.refresh_from_db()
        del self.direccion._change_reason  # como en una edicion posterior (otro request)
        self.direccion.direccion_cuof = "DI-2"
        self.direccion.direccion_ungi = "77"
        self.direccion.save()

        from personalizador.organigrama import historial_unidad
        eventos = {e.titulo: e for e in historial_unidad(self.direccion)}
        self.assertEqual(eventos["Alta de la unidad"].detalles, ["Dependiente de Gerencia Gerencia A"])
        movida = eventos["Pasa a depender de Gerencia Gerencia B"]
        self.assertEqual((movida.detalles, movida.motivo), (["Antes: Gerencia Gerencia A"], "Res. 10/2026"))
        self.assertEqual(eventos["Cambio de datos"].detalles, ["CUOF: DI-1 → DI-2", "UNGI: — → 77"])
        self.assertIn(f"{jefa.agente_nombreyapellido} a cargo (Titular)", eventos)
        self.assertIn(f"{jefe.agente_nombreyapellido} a cargo (Interino)", eventos)
        # La designacion reemplazada no genera un "cese" aparte: lo dice la nueva.
        self.assertFalse([t for t in eventos if t.startswith("Cesa")])
        # Los cambios automaticos (autoridad copiada, sincronizacion) no son eventos.
        self.assertEqual(sum(1 for e in historial_unidad(self.direccion) if e.tipo == "datos"), 1)

    def test_dependientes_agentes_y_baja(self):
        from personalizador.organigrama import crear_dependiente, dar_de_baja, designar_autoridad, mover_agentes, mover_unidad

        departamento = crear_dependiente(self.direccion, "departamento", nombre="Mesa", cuof="DE-1")
        agentes = [self._agente(departamento, "Lopez"), self._agente(departamento, "Diaz")]
        designar_autoridad(departamento, agentes[0], caracter="TIT", desde=date(2026, 1, 1))
        mover_agentes(agentes, self.direccion, motivo="Nota 5/2026")
        dar_de_baja(departamento, fecha=date(2026, 12, 1), motivo="Res. 20/2026")

        titulos_departamento = self._titulos(departamento)
        self.assertIn("Salen 2 agentes hacia Direccion", titulos_departamento)
        self.assertIn("Alta de 2 agentes en la unidad", titulos_departamento)
        self.assertIn(f"Cesa {agentes[0].agente_nombreyapellido}", titulos_departamento)  # cerrada por la baja
        self.assertEqual(titulos_departamento[0], "Baja de la unidad")

        from personalizador.organigrama import historial_unidad
        eventos = {e.titulo: e for e in historial_unidad(self.direccion)}
        ingreso = eventos["Ingresan 2 agentes desde Mesa"]
        self.assertEqual((ingreso.detalles, ingreso.motivo), (["Diaz, Ana; Lopez, Ana"], "Nota 5/2026"))
        self.assertIn("Se crea Departamento Mesa como dependiente", eventos)
        self.assertEqual(eventos["Baja de Departamento Mesa"].motivo, "Res. 20/2026")

        # Un departamento que se va a otra unidad figura en las dos.
        otro = crear_dependiente(self.direccion, "departamento", nombre="Archivo", cuof="DE-2")
        mover_unidad(otro, self.gerencia_b)
        self.assertIn("Departamento Archivo deja de depender de esta unidad", self._titulos(self.direccion))
        self.assertIn("Departamento Archivo pasa a depender de esta unidad", self._titulos(self.gerencia_b))

    def test_vista_y_seccion_del_panel(self):
        url = reverse("personalizador:organigrama-historial", args=["direccion", self.direccion.pk])
        self.assertContains(self.client.get(reverse("personalizador:organigrama-unidad", args=["direccion", self.direccion.pk])), url)
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Alta de la unidad")
        self.assertContains(respuesta, "Dependiente de Gerencia Gerencia A")
        self.assertEqual(self.client.get(reverse("personalizador:organigrama-historial", args=["direccion", 99999])).status_code, 404)

        self.client.logout()
        UserModel.objects.create_user(username="sin_permiso_hist", password="pass1234!")
        self.client.login(username="sin_permiso_hist", password="pass1234!")
        self.assertEqual(self.client.get(url).status_code, 403)


class OrganigramaAFechaTest(TestCase):
    """Organigrama reconstruido a una fecha pasada desde los historiales."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia
        from personalizador.organigrama import designar_autoridad

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.dni = 32000000
        directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia_a = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia A", gerencia_cuof="G-A")
        self.gerencia_b = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia B", gerencia_cuof="G-B")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia_a, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.departamento = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Mesa", departamento_cuof="DE-1")
        self.jefa = self._agente(self.direccion, "Gomez")
        self.lopez = self._agente(self.departamento, "Lopez")
        self.diaz = self._agente(self.departamento, "Diaz")
        designar_autoridad(self.direccion, self.jefa, caracter="TIT", desde=date(2026, 1, 1))
        self._fechar_historial(date(2026, 2, 1))

        self.user = UserModel.objects.create_user(username="org_fecha", password="pass1234!")
        for codename in ("view_directorio", "change_direccion", "change_departamento"):
            self.user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        self.client.login(username="org_fecha", password="pass1234!")

    def _agente(self, unidad, apellido):
        self.dni += 1
        return Agente.objects.create(
            agente_nombres="Ana", agente_apellidos=apellido, sexo=self.genero,
            dni=self.dni, cuil=f"27{self.dni}4", oficina=unidad.oficina_principal(),
        )

    def _fechar_historial(self, fecha):
        """Pasa a `fecha` los registros de historial todavia sin fechar (los de hoy)."""
        from datetime import datetime, time

        from django.utils import timezone

        from personalizador.organigrama import HISTORIALES, _historico

        momento = timezone.make_aware(datetime.combine(fecha, time(12)))
        for modelo in HISTORIALES:
            _historico(modelo).objects.filter(history_date__gte=timezone.now() - timezone.timedelta(hours=1)).update(history_date=momento)

    def _cambios_de_abril(self):
        from personalizador.organigrama import crear_dependiente, designar_autoridad, mover_agentes, mover_unidad

        mover_unidad(self.departamento, self.gerencia_b, motivo="Res. 1/2026")
        mover_agentes([self.lopez], self.direccion)
        interino = self._agente(self.gerencia_b, "Paz")
        designar_autoridad(self.direccion, interino, caracter="INT", desde=date(2026, 4, 1))
        nuevo = crear_dependiente(self.direccion, "departamento", nombre="Archivo", cuof="DE-2")
        self._fechar_historial(date(2026, 4, 15))
        return interino, nuevo

    def test_estructura_autoridad_y_agentes_a_cada_fecha(self):
        from personalizador.organigrama import arbol_organigrama, buscar_nodo

        interino, nuevo = self._cambios_de_abril()

        marzo = arbol_organigrama(fecha=date(2026, 3, 1))
        departamento = buscar_nodo(marzo, f"departamento-{self.departamento.pk}")
        direccion = buscar_nodo(marzo, f"direccion-{self.direccion.pk}")
        self.assertEqual(departamento.padre.clave, f"direccion-{self.direccion.pk}")
        self.assertEqual((direccion.agentes, departamento.agentes, direccion.agentes_total), (1, 2, 3))
        self.assertEqual(direccion.autoridad, self.jefa)
        self.assertEqual(departamento.agentes_en_fecha, [(self.diaz.pk, "Diaz, Ana"), (self.lopez.pk, "Lopez, Ana")])
        self.assertIsNone(buscar_nodo(marzo, f"departamento-{nuevo.pk}"))

        mayo = arbol_organigrama(fecha=date(2026, 5, 1))
        departamento = buscar_nodo(mayo, f"departamento-{self.departamento.pk}")
        direccion = buscar_nodo(mayo, f"direccion-{self.direccion.pk}")
        self.assertEqual(departamento.padre.clave, f"gerencia-{self.gerencia_b.pk}")
        self.assertEqual((direccion.agentes, departamento.agentes), (2, 1))
        self.assertEqual(direccion.autoridad, interino)
        self.assertIsNotNone(buscar_nodo(mayo, f"departamento-{nuevo.pk}"))

    def test_lo_que_existia_antes_del_historial_y_lo_que_no(self):
        from personalizador.organigrama import _estado_en, _historico

        historico = _historico(Agente)
        previo, nuevo = self._agente(self.direccion, "Previo"), self._agente(self.direccion, "Nuevo")
        self._fechar_historial(date(2026, 6, 1))
        historico.objects.filter(id=previo.pk).update(history_type="~")  # ya existia: su primer registro es una edicion
        ids = {f["id"] for f in _estado_en(Agente, date(2026, 3, 1), ["id"])}
        self.assertIn(previo.pk, ids)
        self.assertNotIn(nuevo.pk, ids)

        historico.objects.filter(id=self.diaz.pk).delete()  # sin ningun registro: se toma como esta hoy
        self.assertIn(self.diaz.pk, {f["id"] for f in _estado_en(Agente, date(2026, 3, 1), ["id"])})

    def test_designacion_importada_cubre_fechas_anteriores(self):
        from personalizador.models import DesignacionAutoridad
        from personalizador.organigrama import designaciones_en

        DesignacionAutoridad.objects.filter(designacion_agente=self.jefa).update(designacion_desde=date(2026, 6, 1), designacion_importada=True)
        self.assertEqual(designaciones_en(date(2026, 3, 1))[("direccion", self.direccion.pk)].designacion_agente, self.jefa)
        self.assertEqual(self.direccion.autoridad_en(date(2026, 3, 1)), self.jefa)

    def test_editor_y_panel_a_una_fecha(self):
        _interino, nuevo = self._cambios_de_abril()
        respuesta = self.client.get(reverse("personalizador:organigrama-editar"), {"fecha": "2026-03-01"})
        self.assertContains(respuesta, "Organigrama al 01/03/2026")
        self.assertNotContains(respuesta, 'draggable="true" title=')
        url_panel = reverse("personalizador:organigrama-unidad", args=["departamento", self.departamento.pk])
        self.assertContains(respuesta, f"{url_panel}?fecha=2026-03-01")

        panel = self.client.get(url_panel, {"fecha": "2026-03-01"})
        self.assertContains(panel, "al 01/03/2026")
        self.assertContains(panel, "Dirección Direccion")  # dependia de la Direccion
        self.assertContains(panel, "Lopez, Ana")
        self.assertNotContains(panel, "Dar de baja")
        self.assertContains(self.client.get(reverse("personalizador:organigrama-unidad", args=["departamento", nuevo.pk]), {"fecha": "2026-03-01"}), "no existía")

        # Hoy (o sin fecha) es el organigrama actual, editable.
        self.assertContains(self.client.get(reverse("personalizador:organigrama-editar"), {"fecha": "2999-01-01"}), 'draggable="true" title=')
        self.assertContains(self.client.get(url_panel), "Gerencia B")

    def test_fecha_anterior_al_registro(self):
        respuesta = self.client.get(reverse("personalizador:organigrama-editar"), {"fecha": "2026-01-15"})
        self.assertContains(respuesta, "No hay registros del organigrama del 15/01/2026")
        self.assertContains(respuesta, "desde el 01/02/2026")
        self.assertContains(respuesta, 'min="2026-02-01"')
        self.assertContains(self.client.get(reverse("personalizador:organigrama-editar"), {"fecha": "no"}), "La fecha no es válida")

    def test_registrar_cambios_sin_historial(self):
        from django.core.management import call_command

        from personalizador.organigrama import _estado_en, _historico

        Agente.objects.filter(pk=self.diaz.pk).update(activo=False)  # como el viejo importar_informe_ipduv
        call_command("registrar_cambios_sin_historial", "--dry-run", stdout=StringIO())
        self.assertEqual(_historico(Agente).objects.filter(id=self.diaz.pk).count(), 1)

        salida = StringIO()
        call_command("registrar_cambios_sin_historial", stdout=salida)
        self.assertIn("Se registraron 1 agente(s)", salida.getvalue())
        ultimo = _historico(Agente).objects.filter(id=self.diaz.pk).latest("history_date")
        self.assertFalse(ultimo.activo)
        self.assertEqual(ultimo.history_change_reason, "Cambio hecho sin historial (registrado después)")
        filas = {f["id"]: f for f in _estado_en(Agente, date(2026, 3, 1), ["id", "activo"])}
        self.assertFalse(filas[self.diaz.pk]["activo"])  # fechado justo despues de su ultimo registro


class OrganigramaVacantesTest(TestCase):
    """Listado de unidades activas sin autoridad designada."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia
        from personalizador.organigrama import cerrar_designacion_vigente, designar_autoridad

        genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia = Gerencia.objects.create(gerencia_directorio=self.directorio, gerencia_nombre="Gerencia", gerencia_cuof="G-1")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.sin_designar = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Nunca Designado", departamento_cuof="DE-1")
        self.cesado = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Con Cese", departamento_cuof="DE-2")
        self.cerrado = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Cerrado", departamento_cuof="DE-3")
        self.cerrado.activo = False
        self.cerrado.save()

        def agente(dni, apellido, unidad):
            return Agente.objects.create(
                agente_nombres="Ana", agente_apellidos=apellido, sexo=genero,
                dni=dni, cuil=f"27{dni}4", oficina=unidad.oficina_principal(),
            )
        for unidad, dni in ((self.directorio, 33000001), (self.gerencia, 33000002), (self.direccion, 33000003)):
            designar_autoridad(unidad, agente(dni, f"Jefe {dni}", unidad), caracter="TIT", desde=date(2026, 3, 1))
        self.jefe_cesado = agente(33000004, "Cesado", self.cesado)
        designar_autoridad(self.cesado, self.jefe_cesado, caracter="INT", desde=date(2026, 1, 1))
        cerrar_designacion_vigente(self.cesado, fecha=date(2026, 6, 30), motivo="Renuncia")
        OrganigramaAFechaTest._fechar_historial(self, date(2026, 1, 1))  # la estructura ya existia en enero

        self.user = UserModel.objects.create_user(username="org_vacantes", password="pass1234!")
        for codename in ("view_directorio", "add_designacionautoridad"):
            self.user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        self.client.login(username="org_vacantes", password="pass1234!")
        self.url = reverse("personalizador:organigrama-vacantes")

    def test_vacantes_hoy(self):
        from personalizador.organigrama import vacantes

        lista = vacantes()
        self.assertEqual([v.nodo.unidad.pk for v in lista], [self.cesado.pk, self.sin_designar.pk])  # orden del arbol (por nombre)
        cesado, sin_designar = lista
        self.assertEqual((cesado.ultima.designacion_agente, cesado.desde), (self.jefe_cesado, date(2026, 7, 1)))
        self.assertEqual((sin_designar.ultima, sin_designar.desde), (None, None))

    def test_vacantes_a_una_fecha(self):
        from personalizador.organigrama import vacantes

        # En febrero solo el interino del departamento estaba designado.
        claves = {v.nodo.clave for v in vacantes(fecha=date(2026, 2, 1))}
        self.assertEqual(claves, {
            f"directorio-{self.directorio.pk}", f"gerencia-{self.gerencia.pk}", f"direccion-{self.direccion.pk}",
            f"departamento-{self.sin_designar.pk}",
        })

    def test_vista(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, "Unidades vacantes (2)")
        self.assertContains(respuesta, "Vacante desde el 01/07/2026")
        self.assertContains(respuesta, "Sin designaciones registradas")
        self.assertContains(respuesta, reverse("personalizador:organigrama-designar", args=["departamento", self.sin_designar.pk]))
        self.assertNotContains(respuesta, "Cerrado")
        self.assertContains(self.client.get(reverse("personalizador:organigrama-editar")), self.url)

        # A una fecha es solo lectura.
        respuesta = self.client.get(self.url, {"fecha": "2026-02-01"})
        self.assertContains(respuesta, "Unidades vacantes (4)")
        self.assertNotContains(respuesta, "organigrama/unidad/departamento/%d/designar/" % self.sin_designar.pk)

        self.client.logout()
        UserModel.objects.create_user(username="sin_permiso_vac", password="pass1234!")
        self.client.login(username="sin_permiso_vac", password="pass1234!")
        self.assertEqual(self.client.get(self.url).status_code, 403)


class CargaPorInstrumentoTest(TestCase):
    """Cargas de cambios del organigrama dispuestos por un instrumento, con fecha de vigencia."""

    def setUp(self):
        from personalizador.models import Departamento, Direccion, Directorio, Gerencia

        self.genero = GeneroAgente.objects.create(generoagente_nombre="Test")
        self.dni = 34000000
        directorio = Directorio.objects.create(directorio_nombre="Presidencia", directorio_cuof="D-1")
        self.gerencia_a = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia A", gerencia_cuof="G-A")
        self.gerencia_b = Gerencia.objects.create(gerencia_directorio=directorio, gerencia_nombre="Gerencia B", gerencia_cuof="G-B")
        self.direccion = Direccion.objects.create(direccion_gerencia=self.gerencia_a, direccion_nombre="Direccion", direccion_cuof="DI-1")
        self.departamento = Departamento.objects.create(departamento_direccion=self.direccion, departamento_nombre="Mesa", departamento_cuof="DE-1")
        self.agente = self._agente(self.departamento, "Lopez")
        self._fechar(date(2026, 1, 10))

        self.user = UserModel.objects.create_user(username="org_carga", password="pass1234!")
        for codename in ("view_directorio", "change_direccion", "change_departamento", "change_agente"):
            self.user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label="personalizador"))
        self.client.login(username="org_carga", password="pass1234!")

    def _agente(self, unidad, apellido):
        self.dni += 1
        return Agente.objects.create(
            agente_nombres="Ana", agente_apellidos=apellido, sexo=self.genero,
            dni=self.dni, cuil=f"27{self.dni}4", oficina=unidad.oficina_principal(),
        )

    def _fechar(self, fecha):
        OrganigramaAFechaTest._fechar_historial(self, fecha)

    def _carga(self, vigencia=date(2026, 3, 1)):
        from personalizador.organigrama import iniciar_carga

        return iniciar_carga(self.user, vigencia=vigencia, texto="Decreto 821/2026")

    def _nodo(self, fecha, clave):
        from personalizador.organigrama import arbol_organigrama, buscar_nodo

        return buscar_nodo(arbol_organigrama(fecha=fecha), clave)

    def test_los_cambios_de_la_carga_rigen_desde_su_vigencia(self):
        from personalizador.organigrama import _historico, en_carga, mover_agentes, mover_unidad

        with en_carga(self._carga()):
            mover_unidad(self.departamento, self.gerencia_b)
            mover_agentes([self.agente], self.direccion)

        registro = _historico(type(self.departamento)).objects.filter(id=self.departamento.pk).latest("history_date")
        self.assertEqual(registro.history_change_reason, "Decreto 821/2026")  # sin motivo propio, el instrumento
        self.assertIsNotNone(registro.history_carga_id)

        clave = f"departamento-{self.departamento.pk}"
        self.assertEqual(self._nodo(date(2026, 2, 15), clave).padre.clave, f"direccion-{self.direccion.pk}")
        self.assertEqual(self._nodo(date(2026, 3, 1), clave).padre.clave, f"gerencia-{self.gerencia_b.pk}")
        self.assertEqual(self._nodo(date(2026, 2, 15), clave).agentes, 1)
        self.assertEqual(self._nodo(date(2026, 3, 1), f"direccion-{self.direccion.pk}").agentes, 1)

    def test_una_edicion_posterior_no_pisa_el_cambio_cargado_con_vigencia_anterior(self):
        from personalizador.organigrama import en_carga, mover_agentes

        self.agente.agente_nombres = "Ana Maria"
        self.agente.save()
        self._fechar(date(2026, 5, 1))  # edicion comun de mayo, con la oficina vieja en su foto
        with en_carga(self._carga(date(2026, 3, 1))):
            mover_agentes([self.agente], self.direccion)

        direccion = self._nodo(date(2026, 6, 1), f"direccion-{self.direccion.pk}")
        self.assertEqual(direccion.agentes_en_fecha, [(self.agente.pk, "Lopez, Ana Maria")])
        self.assertEqual(self._nodo(date(2026, 2, 15), f"departamento-{self.departamento.pk}").agentes, 1)

    def test_un_cambio_no_rige_antes_que_lo_que_reemplaza(self):
        from personalizador.organigrama import crear_dependiente, en_carga, mover_unidad

        nuevo = crear_dependiente(self.direccion, "departamento", nombre="Archivo", cuof="DE-2")
        self._fechar(date(2026, 5, 1))
        with en_carga(self._carga(date(2026, 3, 1))):
            mover_unidad(nuevo, self.gerencia_b)

        clave = f"departamento-{nuevo.pk}"
        self.assertIsNone(self._nodo(date(2026, 4, 1), clave))
        self.assertEqual(self._nodo(date(2026, 5, 15), clave).padre.clave, f"gerencia-{self.gerencia_b.pk}")

    def test_historial_y_resumen(self):
        from personalizador.organigrama import designar_autoridad, en_carga, historial_unidad, mover_agentes, mover_unidad, resumen_carga

        carga = self._carga()
        jefa = self._agente(self.gerencia_b, "Gomez")
        with en_carga(carga):
            mover_unidad(self.departamento, self.gerencia_b)
            mover_agentes([self.agente], self.direccion)
            designar_autoridad(self.departamento, jefa, caracter="INT", desde=carga.carga_vigencia)

        movida = next(e for e in historial_unidad(self.departamento) if e.tipo == "dependencia")
        self.assertEqual(movida.fecha, date(2026, 3, 1))
        self.assertIn("vigente desde el 01/03/2026", movida.detalles[-1])

        resumen = resumen_carga(carga)
        self.assertEqual([n.unidad for n, _eventos in resumen["unidades"]], [self.departamento])
        self.assertIn("Pasa a depender de Gerencia Gerencia B", [e.titulo for e in resumen["unidades"][0][1]])
        self.assertEqual(resumen["traslados"], [("Mesa", "Direccion", ["Lopez, Ana"])])
        self.assertEqual([d.designacion_agente for d in resumen["designaciones"]], [jefa])

    def test_flujo_desde_el_editor(self):
        from personalizador.models import CargaOrganigrama

        url = reverse("personalizador:organigrama-carga")
        self.assertContains(self.client.get(url), "Empezar la carga")
        respuesta = self.client.post(url, {"texto": "Decreto 821/2026", "vigencia": "2026-03-01"})
        self.assertEqual((respuesta.status_code, respuesta["HX-Refresh"]), (204, "true"))
        carga = CargaOrganigrama.objects.get()
        self.assertEqual((carga.carga_usuario, carga.abierta), (self.user, True))

        editor = self.client.get(reverse("personalizador:organigrama-editar"))
        self.assertContains(editor, "Carga en curso: <strong>Decreto 821/2026</strong>")

        # Los formularios vienen con el instrumento y la vigencia, y lo guardado queda en la carga.
        url_mover = reverse("personalizador:organigrama-mover", args=["departamento", self.departamento.pk])
        self.assertContains(self.client.get(url_mover), 'value="Decreto 821/2026"')
        self.assertContains(self.client.get(reverse("personalizador:organigrama-reestructurar", args=["departamento", self.departamento.pk])), 'value="2026-03-01"')
        self.client.post(url_mover, {"nuevo_padre": f"gerencia-{self.gerencia_b.pk}", "motivo": "Decreto 821/2026"})
        registro = type(self.departamento).departamento_history.model.objects.filter(id=self.departamento.pk).latest("history_date")
        self.assertEqual(registro.history_carga_id, carga.pk)

        respuesta = self.client.post(reverse("personalizador:organigrama-carga-terminar"))
        self.assertRedirects(respuesta, reverse("personalizador:organigrama-carga-resumen", args=[carga.pk]), fetch_redirect_response=False)
        carga.refresh_from_db()
        self.assertFalse(carga.abierta)
        resumen = self.client.get(reverse("personalizador:organigrama-carga-resumen", args=[carga.pk]))
        self.assertContains(resumen, "Pasa a depender de Gerencia Gerencia B")
        self.assertNotContains(self.client.get(reverse("personalizador:organigrama-editar")), "Carga en curso")

        # Sin carga abierta los cambios no quedan en ninguna.
        self.client.post(url_mover, {"nuevo_padre": f"direccion-{self.direccion.pk}", "motivo": ""})
        registro = type(self.departamento).departamento_history.model.objects.filter(id=self.departamento.pk).latest("history_date")
        self.assertIsNone(registro.history_carga_id)

    def test_validaciones_y_permisos(self):
        url = reverse("personalizador:organigrama-carga")
        self.assertContains(self.client.post(url, {"texto": "", "vigencia": "2026-03-01"}), "Indicá un instrumento")
        self.assertContains(self.client.post(url, {"texto": "Decreto 1", "vigencia": "2999-01-01"}), "no puede ser posterior a hoy")

        self.client.logout()
        lector = UserModel.objects.create_user(username="org_lector_carga", password="pass1234!")
        lector.user_permissions.add(Permission.objects.get(codename="view_directorio", content_type__app_label="personalizador"))
        self.client.login(username="org_lector_carga", password="pass1234!")
        self.assertEqual(self.client.get(url).status_code, 403)


class ManualesAyudaPersonalizadorTest(TestCase):
    """Los manuales de ayuda de RRHH cargan, todas sus capturas existen en static y piden el
    permiso de la pantalla que explican."""

    def test_manuales_cargan_y_sus_imagenes_existen(self):
        import re
        from django.conf import settings
        from django.contrib.staticfiles import finders

        self.client.force_login(get_user_model().objects.create_superuser(username="tester", password="testpass123"))
        for nombre in ("ayuda-plantillas-resolucion-licencia", "ayuda-organigrama"):
            with self.subTest(manual=nombre):
                response = self.client.get(reverse(f"personalizador:{nombre}"))
                self.assertEqual(response.status_code, 200)
                imagenes = re.findall(r'<img[^>]+src="([^"]+)"', response.content.decode())
                self.assertTrue(imagenes)
                for src in imagenes:
                    ruta = src.removeprefix(settings.STATIC_URL)
                    self.assertIsNotNone(finders.find(ruta), f"Falta la imagen {ruta}")

    def test_manual_organigrama_pide_permiso_del_editor(self):
        usuario = get_user_model().objects.create_user(username="sinpermiso", password="testpass123")
        self.client.force_login(usuario)
        url = reverse("personalizador:ayuda-organigrama")
        self.assertEqual(self.client.get(url).status_code, 403)
        usuario.user_permissions.add(Permission.objects.get(codename="view_directorio", content_type__app_label="personalizador"))
        self.assertEqual(self.client.get(url).status_code, 200)
