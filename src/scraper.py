import yaml
import os
import asyncio
import re
import json
# Importamos TimeoutError de la versión asíncrona de Playwright
from playwright.async_api import async_playwright, TimeoutError
from datetime import datetime, timedelta, timezone
# from . import drive_uploader


# 1. Carga de Configuración
def load_config(config_path='config/config.yaml'):
    """Carga y devuelve los parámetros de configuración desde un archivo YAML."""
    try:
        # Asumiendo que __file__ existe en el entorno donde se ejecuta
        abs_path = os.path.join(os.path.dirname(
            os.path.dirname(__file__)), config_path)
        with open(abs_path, 'r') as f:
            config = yaml.safe_load(f)
        return config
    except Exception as e:
        print(f"ERROR al cargar la configuración: {e}")
        return None


# 2. Lógica de Ventana de Fechas
def calculate_dates_to_scrape(date_logic):
    """Calcula una lista de fechas de salida a scrapear."""
    dates_list = set()
    now = datetime.now(timezone.utc).date()

    min_days = date_logic.get('min_days_ahead', 0)
    max_days = date_logic.get('max_days_ahead', 365)
    short_term_days = date_logic.get('short_term_days', 30)
    short_term_freq = date_logic.get('short_term_frequency', 1)
    long_term_freq = date_logic.get('long_term_frequency', 7)

    # Segmento Corto Plazo
    current_day = now + timedelta(days=min_days)
    end_short_term = now + timedelta(days=short_term_days)

    while current_day <= end_short_term and current_day.toordinal() <= (now + timedelta(days=max_days)).toordinal():
        dates_list.add(current_day.isoformat())
        current_day += timedelta(days=short_term_freq)

    # Segmento Largo Plazo
    start_long_term = end_short_term + timedelta(days=1)
    current_day = start_long_term
    end_long_term = now + timedelta(days=max_days)

    while current_day.toordinal() <= end_long_term.toordinal():
        dates_list.add(current_day.isoformat())
        current_day += timedelta(days=long_term_freq)

    return sorted(list(dates_list))


# 3. Logica de Normalización de Datos
def normalize_last_updated(raw_string, run_timestamp_utc_str):
    """Convierte 'x units ago' a un timestamp UTC absoluto (ISO 8601 con Z)."""
    try:
        now_utc = datetime.fromisoformat(
            run_timestamp_utc_str.replace('Z', '+00:00'))
        match = re.search(
            r'(\d+)\s+(min|hour|day)s?', raw_string, re.IGNORECASE)

        if not match:
            return None
        value = int(match.group(1))
        unit = match.group(2).lower()

        if 'min' in unit:
            delta = timedelta(minutes=value)
        elif 'hour' in unit:
            delta = timedelta(hours=value)
        elif 'day' in unit:
            delta = timedelta(days=value)
        else:
            return None

        updated_datetime = now_utc - delta
        return updated_datetime.isoformat().replace('+00:00', 'Z')
    except Exception as e:
        print(f"Error normalizando timestamp '{raw_string}': {e}")
        return None


def parse_pricing_raw(raw_string):
    """Extrae monto, moneda y programa de strings de precios."""
    data = {"points_amount": None, "points_program_currency": None,
            "cash_copay_amount": None, "cash_copay_currency": None}

    try:
        # 1. Parsing de Puntos
        # Se corrigió para ser más flexible con 'miles' o 'points'
        points_match = re.search(
            r'([\d\.]+)([kK]?)\s+([\w\s]+?)\s+(?:miles|points)', raw_string, re.IGNORECASE)
        if points_match:
            amount_raw = points_match.group(1).replace(',', '')
            multiplier = points_match.group(2).lower()
            amount = float(amount_raw) * (1000 if multiplier == 'k' else 1)
            data['points_amount'] = int(amount)
            data['points_program_currency'] = points_match.group(3).strip()

        # 2. Parsing de Copago en Efectivo
        cash_match = re.search(r'[\+\s](\$|€|£)\s*([\d,\.]+)', raw_string)
        if cash_match:
            currency_symbol = cash_match.group(1)
            amount = float(cash_match.group(2).replace(',', ''))
            currency_map = {'$': 'USD', '€': 'EUR', '£': 'GBP'}

            data['cash_copay_amount'] = amount
            data['cash_copay_currency'] = currency_map.get(
                currency_symbol, currency_symbol)

    except Exception as e:
        print(f"Error parseando precio '{raw_string}': {e}")

    return data


# 4. Interaccion con Playwright
async def perform_search(page, origin, destination, departure_date, is_initial_search=True):
    """
    Realiza la navegación y búsqueda inicial.
    """
    base_url = "https://seats.aero/"
    # Selector de tabla basado en el HTML de DataTables
    results_selector = 'table.dataTable'

    if is_initial_search:
        try:
            await page.goto(base_url, wait_until='domcontentloaded')

            print(
                f"  Rellenando: {origin} -> {destination} ({departure_date})")

            # === 1. LIMPIEZA UNIVERSAL DE SELECCIONES POR DEFECTO Y FECHA ===
            # Limpiar Origen/Destino (CÓDIGO ORIGINAL DEL CLIENTE)
            deselect_buttons_locator = page.locator("button.vs__deselect")
            initial_count = await deselect_buttons_locator.count()

            if initial_count > 0:
                print(
                    f"  -> Se encontraron {initial_count} selecciones por defecto. Limpiando...")
                for _ in range(initial_count):
                    await page.locator("button.vs__deselect:visible").first.click()
                print(
                    "  -> Limpieza de campos (Origen y Destino) completada exitosamente.")

            # Limpiar Campo de Fecha (Puede tener una fecha por defecto)
            date_clear_button = page.locator(
                'button[data-test-id="clear-input-value-btn"]')
            if await date_clear_button.is_visible():
                await date_clear_button.click()
                print("  -> Limpieza del campo de fecha por defecto completada.")

            await page.wait_for_timeout(500)

            # === 2. INTERACCIÓN DE CAMPOS (ORIGEN) ===
            origin_combobox_selector = "//label[contains(text(), 'Desde') or contains(text(), 'From')]/following-sibling::div[@dir='auto']"
            origin_input_selector = origin_combobox_selector + \
                "//input[@class='vs__search']"

            # 2a. Click en el contenedor para abrir
            await page.click(origin_combobox_selector, timeout=10000)
            # 2b. Llenar el input
            await page.fill(origin_input_selector, origin, timeout=5000)

            # Pausa y Selector robusto (soluciona el LHR-DFW Timeout)
            await page.wait_for_timeout(500)

            # 2c. ESPERAR Y HACER CLIC DIRECTAMENTE EN LA OPCIÓN
            option_locator_origin = page.locator(
                f"//li[contains(., '{origin}')]").first

            await option_locator_origin.wait_for(state='visible', timeout=10000)
            await option_locator_origin.click()  # Clic directo

            # === 3. INTERACCIÓN DE CAMPOS (DESTINO) ===
            destination_combobox_selector = "//label[contains(text(), 'A') or contains(text(), 'To') or contains(text(), 'Destino') or contains(text(), 'Hasta')]/following-sibling::div[@dir='auto']"
            destination_input_selector = destination_combobox_selector + \
                "//input[@class='vs__search']"

            # 3a. Click en el contenedor para abrir
            await page.click(destination_combobox_selector, timeout=10000)
            # 3b. Llenar el input
            await page.fill(destination_input_selector, destination, timeout=5000)

            # Pausa y Selector robusto
            await page.wait_for_timeout(500)

            # 3c. ESPERAR Y HACER CLIC DIRECTAMENTE EN LA OPCIÓN
            option_locator_destination = page.locator(
                f"//li[contains(., '{destination}')]").first

            await option_locator_destination.wait_for(state='visible', timeout=10000)
            await option_locator_destination.click()  # Clic directo

            # === 4. Campo Fecha - Corrección Definitiva para Calendario ===
            try:
                # Convertimos YYYY-MM-DD a MM/DD/YYYY (el formato que usa la web)
                year, month, day = departure_date.split('-')
                formatted_date = f"{month}/{day}/{year}"
            except Exception:
                formatted_date = departure_date

            date_input_selector = "//label[contains(text(), 'Fecha de salida') or contains(text(), 'Departure Date')]/following-sibling::div//input"

            # 4a. Clic para enfocar y abrir el calendario
            await page.click(date_input_selector, timeout=5000)
            await page.wait_for_timeout(300)

            # 4b. Llenar la fecha
            await page.fill(date_input_selector, formatted_date, timeout=5000)

            # 4c. Presionar TAB para salir del campo de fecha y cerrar el calendario
            await page.keyboard.press('Tab')
            await page.wait_for_timeout(500)
            print(f"  -> Fecha de salida ingresada: {formatted_date}")

            # === 5. Botón de Búsqueda - CORRECCIÓN ===
            # Opción 1: Selector más robusto que ignora la clase CSS, solo busca el texto "Buscar" o "Search".
            search_button_selector_xpath = '//button[contains(text(), "Buscar") or contains(text(), "Search")]'

            # Opción 2 (Fallback si el XPath es lento): Busca el botón azul y tipo submit.
            search_button_selector_css = 'button[type="submit"].btn-primary:visible'

            # Esperar a que esté habilitado y visible. Usamos el selector XPath más flexible.
            await page.wait_for_selector(search_button_selector_xpath, state='visible', timeout=10000)

            # Hacer clic, usando el selector CSS que es más preciso.
            await page.click(search_button_selector_css)

            # Espera de cortesía para el envío del formulario.
            await page.wait_for_timeout(1000)

        except Exception as e:
            print(
                f"  ❌ ERROR crítico durante la interacción inicial {origin}-{destination} ({departure_date}). Error: {e}")
            return False

    # === 6. Esperar Resultados ===
    try:
        await page.wait_for_selector(results_selector, timeout=45000)
        print(
            f"  ✅ Resultados cargados para {origin}-{destination} en {departure_date} (Página actual).")
        return True

    except TimeoutError:
        print(
            f"  ⚠️ No se encontraron resultados (tabla de vuelos no visible) para {origin}-{destination} en {departure_date}. Continuar.")
        return False


# 5. Extraccion y Paginacion
async def extract_flights_from_page(page, origin, destination, departure_date, target_programs, run_timestamp_utc):
    """
    Extrae datos de TODAS las clases de vuelo disponibles en la página actual de la tabla.
    Abre el modal una vez por fila para obtener los legs.
    """
    scraped_flights = []
    # Selector de fila basado en la estructura de DataTables (sin clase)
    row_selector = 'table.dataTable tbody tr'
    modal_selector = 'div[aria-modal="true"].flight-details-modal'

    # Mapeo de columnas de clase (td:nth-child(X)) a nombres de clase
    # Col 6: Economy, Col 7: Premium, Col 8: Business, Col 9: First
    class_columns = {
        'td:nth-child(6)': 'Economy',
        'td:nth-child(7)': 'Premium',
        'td:nth-child(8)': 'Business',
        'td:nth-child(9)': 'First',
    }

    try:
        rows = await page.locator(row_selector).all()
    except Exception as e:
        print(f"Error al localizar filas de la tabla: {e}")
        return []

    print(f"  Procesando {len(rows)} filas de la página actual.")

    for row in rows:
        program_name = None
        legs_data = []  # Inicializamos legs_data para cada fila

        try:
            # --- 1. DATOS COMUNES POR FILA ---
            # Col 3: Program
            program_name_raw = await row.locator('td:nth-child(3)').inner_text()
            # Limpiamos el nombre del programa (ej: "Smiles" de "Icon Smiles")
            program_name = program_name_raw.split('\n')[-1].strip()

            if program_name not in target_programs:
                continue

            # Col 2: Last Seen
            last_updated_raw = await row.locator('td:nth-child(2)').inner_text()
            last_updated_utc = normalize_last_updated(
                last_updated_raw, run_timestamp_utc)

            # --- 2. CLICK MODAL (UNA VEZ) PARA OBTENER LEGS ---
            try:
                # Col 10: Button (open-modal-btn)
                details_button_selector = 'td:nth-child(10) button.open-modal-btn'
                await row.locator(details_button_selector).click(timeout=5000)
                await page.wait_for_selector(modal_selector, state='visible', timeout=15000)
                modal = page.locator(modal_selector).first

                # Paginación interna del Modal ("Show More")
                while True:
                    show_more_selector = 'button:has-text(/Show more|Mostrar más/i)'
                    show_more_button = modal.locator(show_more_selector)

                    if await show_more_button.is_visible(timeout=1000):
                        await show_more_button.click()
                        await page.wait_for_timeout(300)
                    else:
                        break

                # Extracción de Legs Data
                leg_selector = modal_selector + ' div.leg-details'
                leg_elements = await modal.locator(leg_selector).all()

                for leg_elem in leg_elements:
                    legs_data.append({
                        "leg_departure_datetime": await leg_elem.locator('.departure-time').inner_text(),
                        "leg_arrival_datetime": await leg_elem.locator('.arrival-time').inner_text(),
                        "leg_flight_number": await leg_elem.locator('.flight-number').inner_text(),
                        "leg_distance": None,
                        "leg_airplane": await leg_elem.locator('.aircraft-type').inner_text(),
                        "leg_class": None,  # Se rellenará al extraer la clase de la tabla
                    })
            except Exception as e_modal:
                print(
                    f"  ⚠️ No se pudo abrir o procesar el modal de detalles para {program_name}. Usando legs vacíos. Error: {e_modal}")
                legs_data = []

            finally:
                # Cerrar el modal
                try:
                    close_button_selector = f'{modal_selector} button.close-button, {modal_selector} button[aria-label="Close"]'
                    await page.click(close_button_selector, timeout=1000)
                    await page.wait_for_selector(modal_selector, state='hidden', timeout=5000)
                except Exception:
                    pass

            # --- 3. ITERAR SOBRE CLASES Y EXTRAER PRECIO ---
            stops = len(legs_data) - 1 if legs_data else 0

            for col_selector, class_name in class_columns.items():
                class_cell = row.locator(col_selector)

                # Buscamos el badge de precio que NO sea 'Not Available' (bg-secondary)
                badge_locator = class_cell.locator(
                    'span.badge:not(.bg-secondary)')

                if await badge_locator.count() > 0:
                    try:
                        pricing_raw = await badge_locator.inner_text()
                        pricing_data = parse_pricing_raw(pricing_raw)

                        # Creamos una copia de los legs para esta clase
                        current_legs = [l.copy() for l in legs_data]
                        for leg in current_legs:
                            # Asignamos el nombre de la clase real a cada segmento
                            leg['leg_class'] = class_name

                        flight_data = {
                            "inputs_from": origin, "inputs_to": destination, "program": program_name,
                            "departure_date": departure_date,
                            "duration": None,
                            "class": class_name,
                            "stops": stops, "flight_number": None,
                            "last_updated": last_updated_utc,
                            "points_price_raw": pricing_raw, **pricing_data,
                            "cash_copay_raw": pricing_raw, "cents_per_point": None, "total_value_usd": None,
                            "legs": current_legs,
                            "scraped_at_utc": run_timestamp_utc
                        }
                        scraped_flights.append(flight_data)

                    except Exception as e_class:
                        print(
                            f"    Error extrayendo clase {class_name} para {program_name}: {e_class}")

        except Exception as e:
            program_info = f"({program_name})" if program_name else ""
            print(
                f"  ❌ Error en extracción de fila de vuelo {program_info}: {e}")
            pass

    return scraped_flights


# 6. Modulo principal de ejecucion asincrona
async def run_scraper_async(run_timestamp_utc):
    """Orquesta la carga de configuración y el ciclo de scraping principal, incluyendo paginación y manejo de reintentos."""

    config = load_config()
    if not config:
        return

    routes = config.get('routes', [])
    target_programs = config.get('target_programs', [])
    date_logic = config.get('date_logic', {})
    dates_to_scrape = calculate_dates_to_scrape(date_logic)

    print(
        f"Total de rutas: {len(routes)}. Total de fechas: {len(dates_to_scrape)}")

    launch_options = {
        # Usamos 'config.get' para leer de config.yaml si está disponible
        'headless': config.get('playwright_headless', False),
        'timeout': 60000
    }

    # Inicializamos browser y context fuera del try para que sean accesibles en finally
    browser = None

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(**launch_options)
            context = await browser.new_context()
            page = await context.new_page()

            all_flights_data = []

            # === CICLO PRINCIPAL DE RUTAS Y FECHAS ===
            for route in routes:
                origin = route.get('origin')
                destination = route.get('destination')

                if not origin or not destination:
                    print("⚠️ Advertencia: Ruta incompleta, saltando.")
                    continue

                print(f"\n--- Procesando ruta: {origin} -> {destination} ---")

                for departure_date in dates_to_scrape:
                    print(f"  -> Buscando para la fecha: {departure_date}")

                    # === CICLO DE RETRY PARA LA BÚSQUEDA INICIAL (CON BACKOFF EXPONENCIAL) ===
                    max_retries = 3
                    base_delay = 5  # segundos de espera inicial
                    initial_search_successful = False

                    for attempt in range(max_retries):
                        if attempt > 0:
                            # 5s, 10s, 20s (base * 2^0, base * 2^1, base * 2^2)
                            wait_time = base_delay * (2 ** (attempt - 1))
                            print(
                                f"  [Intento {attempt + 1}/{max_retries}] Búsqueda fallida. Reintentando en {wait_time} segundos (Backoff).")
                            await page.wait_for_timeout(wait_time * 1000)

                        success = await perform_search(page, origin, destination, departure_date, is_initial_search=True)

                        if success:
                            initial_search_successful = True
                            break  # Éxito: Salir del ciclo de reintento

                    if not initial_search_successful:
                        print(
                            f"  ❌ Búsqueda fallida después de {max_retries} intentos. Saltando a la siguiente fecha.")
                        continue  # Salta a la siguiente departure_date

                    # === INICIO DEL CICLO DE PAGINACIÓN ===
                    page_number = 1
                    while True:
                        print(f"  -> Procesando Página {page_number}...")

                        # 2. Extraer datos de la página actual
                        current_flights = await extract_flights_from_page(
                            page, origin, destination, departure_date, target_programs, run_timestamp_utc
                        )
                        all_flights_data.extend(current_flights)

                        # 3. Verificar y hacer clic en el botón Siguiente
                        next_button_selector = '#DataTables_Table_0_wrapper li.dt-paging-next:not(.disabled) a'
                        next_button_locator = page.locator(
                            next_button_selector).first

                        if await next_button_locator.is_visible():
                            print(
                                f"  -> Paginando a la siguiente página (Página {page_number + 1})...")
                            await next_button_locator.click()
                            await page.wait_for_selector('table.dataTable', state='visible')
                            await page.wait_for_timeout(1000)
                            page_number += 1
                        else:
                            print("  -> No hay más páginas para esta búsqueda.")
                            break
                    # === FIN DEL CICLO DE PAGINACIÓN ===

                    # Pausa de cortesía entre fechas
                    await page.wait_for_timeout(500)

        except Exception as e:
            # Esto captura errores generales (no KeyboardInterrupt) y los reporta
            print(f"Ocurrió un error grave durante el scraping principal: {e}")

        # === MANEJO ROBUSTO DEL CIERRE DEL NAVEGADOR ===
        finally:
            if browser:
                try:
                    await browser.close()
                except Exception:
                    # Este 'except' silencioso es CLAVE para manejar TargetClosedError
                    # o errores de conexión que ocurren después de un KeyboardInterrupt.
                    pass
            print("Navegador cerrado.")

    final_output = {
        "run_timestamp_utc": run_timestamp_utc,
        "origin_dest_pairs": all_flights_data
    }

    print(
        f"\nPROCESO FINALIZADO. Resultados totales recolectados: {len(all_flights_data)}")

    # Para test locales: Guardado de resultados en JSON
    if final_output["origin_dest_pairs"]:

        output_dir = 'output'

        try:
            # Crea la carpeta 'output' si no existe
            os.makedirs(output_dir, exist_ok=True)
        except Exception as e:
            print(
                f"❌ ERROR al crear la carpeta '{output_dir}': {e}. Guardando en la raíz.")
            output_dir = '.'

        # Formato del timestamp para el nombre del archivo
        timestamp_formatted = run_timestamp_utc.replace(
            'T', '_').replace(':', '').replace('-', '').replace('Z', '')
        file_name = f"output_LOCAL_TEST_{timestamp_formatted}.json"
        full_path = os.path.join(output_dir, file_name)

        try:
            with open(full_path, 'w', encoding='utf-8') as f:
                json.dump(final_output, f, ensure_ascii=False, indent=4)

            print(f"✅ ÉXITO: Archivo de prueba guardado en: {full_path}")

        except Exception as e:
            print(f"❌ ERROR al guardar el archivo JSON localmente: {e}")
    else:
        print("No se encontraron resultados de vuelos para guardar.")

    # LLAMADA A LA ENTREGA DE GOOGLE DRIVE (Descomentar si aplica)
    # if final_output["origin_dest_pairs"]:
    #     try:
    #         drive_uploader.deliver_json_to_drive(
    #             run_timestamp_utc, final_output)
    #     except Exception as e:
    #         print(f"ADVERTENCIA: Falló la entrega a Google Drive: {e}")


# Main
if __name__ == "__main__":
    run_timestamp_utc = datetime.now(
        timezone.utc).isoformat().replace('+00:00', 'Z')
    print(f"Timestamp de Ejecución (UTC): {run_timestamp_utc}")

    # Este bloque maneja la interrupción en el nivel superior.
    try:
        asyncio.run(run_scraper_async(run_timestamp_utc))
    except KeyboardInterrupt:
        print("\nEjecución interrumpida por el usuario.")
    # El bloque finally de run_scraper_async asegura que el navegador se cierre.
