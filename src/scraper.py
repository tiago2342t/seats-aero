import yaml
import os
import asyncio
import re
import json
from playwright.async_api import async_playwright
from playwright.sync_api import TimeoutError
from datetime import datetime, timedelta, timezone
# from . import drive_uploader



# Carga de Configuración
def load_config(config_path='config/config.yaml'):
    """Carga y devuelve los parámetros de configuración desde un archivo YAML."""
    try:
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
    current_day = max(current_day, end_short_term +
                      timedelta(days=long_term_freq))
    end_long_term = now + timedelta(days=max_days)

    while current_day.toordinal() <= end_long_term.toordinal():
        dates_list.add(current_day.isoformat())
        current_day += timedelta(days=long_term_freq)

    return sorted(list(dates_list))


# Logica de Normalización de Datos
def normalize_last_updated(raw_string, run_timestamp_utc_str):
    """Convierte 'x units ago' a un timestamp UTC absoluto (ISO 8601 con Z)."""
    now_utc = datetime.fromisoformat(
        run_timestamp_utc_str.replace('Z', '+00:00'))
    match = re.search(r'(\d+)\s+(min|hour|day)s?', raw_string, re.IGNORECASE)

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


def parse_pricing_raw(raw_string):
    """Extrae monto, moneda y programa de strings de precios."""
    data = {"points_amount": None, "points_program_currency": None,
            "cash_copay_amount": None, "cash_copay_currency": None}

    # 1. Parsing de Puntos
    points_match = re.search(
        r'([\d\.]+)([kK]?)\s+([\w\s]+?)\s+miles', raw_string)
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

    return data


# Interaccion con Playwright
async def perform_search(page, origin, destination, departure_date):
    """
    Navega a la página base, limpia todas las selecciones por defecto,
    formatea la fecha y ejecuta una búsqueda robusta a las traducciones y errores de servidor.
    """
    base_url = "https://seats.aero/"

    try:
        await page.goto(base_url, wait_until='domcontentloaded')

        print(f"  Rellenando: {origin} -> {destination} ({departure_date})")

        # === 1. LIMPIEZA UNIVERSAL DE SELECCIONES POR DEFECTO ===
        deselect_buttons_locator = page.locator("button.vs__deselect")
        initial_count = await deselect_buttons_locator.count()

        if initial_count > 0:
            print(
                f"  -> Se encontraron {initial_count} selecciones por defecto. Limpiando...")
            for i in range(initial_count):
                await deselect_buttons_locator.first.click()
                await page.wait_for_timeout(200)
            print("  -> Limpieza de campos (Origen y Destino) completada exitosamente.")

        # === 2. INTERACCIÓN DE CAMPOS CON CAMPOS LIMPIOS (ORIGEN) ===
        origin_combobox_selector = "//label[text()='Desde']/following-sibling::div[@dir='auto'] | //label[text()='From']/following-sibling::div[@dir='auto']"
        origin_input_selector = origin_combobox_selector + \
            "//input[@class='vs__search']"

        origin_combobox_locator = page.locator(origin_combobox_selector)
        origin_input_locator = page.locator(origin_input_selector)

        await origin_combobox_locator.click(timeout=10000)
        await origin_input_locator.wait_for(state='visible', timeout=5000)
        await origin_input_locator.type(origin)

        await page.wait_for_timeout(500)
        await page.keyboard.press('Enter')

        # === 3. INTERACCIÓN DE CAMPOS CON CAMPOS LIMPIOS (DESTINO) ===
        destination_labels = ['A', 'To', 'Destino', 'Hasta']
        label_conditions = [
            f"//label[text()='{label}']/following-sibling::div[@dir='auto']" for label in destination_labels]
        destination_combobox_selector = " | ".join(label_conditions)
        destination_input_selector = destination_combobox_selector + \
            "//input[@class='vs__search']"

        destination_combobox_locator = page.locator(
            destination_combobox_selector)
        destination_input_locator = page.locator(destination_input_selector)

        await destination_combobox_locator.click(timeout=10000)
        await destination_input_locator.wait_for(state='visible', timeout=5000)
        await destination_input_locator.type(destination)

        await page.wait_for_timeout(500)
        await page.keyboard.press('Enter')

        # === 4. Campo Fecha (Corrección de Formato y Confirmación) ===

        # El sistema espera 'MM/DD/YYYY' (ej: 12/10/2025)
        try:
            year, month, day = departure_date.split('-')
            formatted_date = f"{month}/{day}/{year}"
        except:
            formatted_date = departure_date

        # Selector del input basado en la estructura del HTML
        date_input_selector = 'label:has-text("Fecha de salida") + div input'

        await page.click(date_input_selector)
        await page.fill(date_input_selector, formatted_date)

        await page.keyboard.press('Enter')

        # === 5. Botón de Búsqueda (Uso del selector type="submit" para máxima fiabilidad) ===

        # Esperamos un segundo para que los componentes confirmen sus valores antes de enviar.
        await page.wait_for_timeout(1000)

        # Selector más robusto para el botón de envío
        search_button_selector = 'button[type="submit"]'

        await page.click(search_button_selector)

        # === 6. Esperar Resultados (Manejo de "No Hay Vuelos") ===
        results_selector = 'table.dataTable'

        try:
            # Esperamos la tabla. Si no aparece en 30s, es que no hay resultados.
            await page.wait_for_selector(results_selector, timeout=30000)

            # Si el selector aparece, el resultado se carga
            print(
                f"  ✅ Resultados cargados para {origin}-{destination} en {departure_date}")
            return True

        except TimeoutError:
            # Captura el caso de "No hay vuelos" y continúa
            print(
                f"  ⚠️ No se encontraron resultados (tabla de vuelos no visible) para {origin}-{destination} en {departure_date}. Continuar.")
            return True

    except Exception as e:
        # Captura errores críticos de interacción (ej. no encuentra el campo de origen/destino)
        print(
            f"  ❌ ERROR crítico durante la interacción {origin}-{destination} ({departure_date}). Error: {e}")
        return False


# Extraccion y Paginacion
async def extract_flight_data(page, origin, destination, departure_date, target_programs, run_timestamp_utc):
    """Extrae datos de la tabla, abre modales, maneja paginación y normaliza."""

    scraped_flights = []
    row_selector = 'table.results-table tbody tr'
    modal_selector = 'div.flight-details-modal'  # Asumido

    try:
        rows = await page.locator(row_selector).all()
    except Exception:
        return []

    for row in rows:
        try:
            # Extracción rápida de la fila
            program_element = row.locator('.program-name').first  # Asumido
            program_name = await program_element.inner_text()

            if program_name not in target_programs:
                continue

            # Asumido
            class_name = await row.locator('.class-name').first.inner_text()
            # Asumido
            duration_raw = await row.locator('.duration').first.inner_text()

            # Clic en el botón de detalles 'i'
            details_button_selector = 'button.details-button'  # Asumido
            await row.locator(details_button_selector).click(timeout=5000)
            await page.wait_for_selector(modal_selector, state='visible', timeout=10000)
            modal = page.locator(modal_selector).first

            # Paginación ("Show More")
            while True:
                show_more_selector = modal_selector + \
                    ' button:has-text("Show more")'
                try:
                    await page.click(show_more_selector, timeout=1000)
                    await page.wait_for_timeout(500)
                except Exception:
                    break

            # Extracción de detalles del Modal
            # Asumido
            pricing_raw = await modal.locator('.points-price-text').first.inner_text()
            # Asumido
            last_updated_raw = await modal.locator('.last-updated-text').first.inner_text()

            pricing_data = parse_pricing_raw(pricing_raw)
            last_updated_utc = normalize_last_updated(
                last_updated_raw, run_timestamp_utc)

            # Extracción de Legs
            legs_data = []
            leg_selector = modal_selector + ' div.leg-details'  # Asumido
            leg_elements = await modal.locator(leg_selector).all()

            for leg_elem in leg_elements:
                legs_data.append({
                    # Asumido
                    "leg_departure_datetime": await leg_elem.locator('.departure-time').inner_text(),
                    # Asumido
                    "leg_arrival_datetime": await leg_elem.locator('.arrival-time').inner_text(),
                    # Asumido
                    "leg_flight_number": await leg_elem.locator('.flight-number').inner_text(),
                    "leg_distance": None,
                    # Asumido
                    "leg_airplane": await leg_elem.locator('.aircraft-type').inner_text(),
                    "leg_class": class_name,
                })

            # Construir el objeto de vuelo
            flight_data = {
                "inputs_from": origin, "inputs_to": destination, "program": program_name,
                "departure_date": departure_date, "duration": duration_raw, "class": class_name,
                "stops": len(legs_data) - 1, "flight_number": None, "last_updated": last_updated_utc,
                "points_price_raw": pricing_raw, **pricing_data,
                "cash_copay_raw": pricing_raw, "cents_per_point": None, "total_value_usd": None,
                "legs": legs_data
            }
            scraped_flights.append(flight_data)

        except Exception as e:
            # print(f"  ❌ Error en extracción o modal de {program_name}: {e}")
            pass  # Continúa con el siguiente resultado si falla la extracción

        finally:
            # Cerrar el modal
            try:
                close_button_selector = modal_selector + ' button.close-button'  # Asumido
                await page.click(close_button_selector, timeout=1000)
            except Exception:
                pass

    return scraped_flights


# 6. Modulo principal de ejecucion asincrona
async def run_scraper_async(run_timestamp_utc):
    """Orquesta la carga de configuración y el ciclo de scraping principal."""

    config = load_config()
    if not config:
        return

    routes = config.get('routes', [])
    target_programs = config.get('target_programs', [])
    date_logic = config.get('date_logic', {})
    dates_to_scrape = calculate_dates_to_scrape(date_logic)

    print(
        f"Total de rutas: {len(routes)}. Total de fechas: {len(dates_to_scrape)}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()

        all_flights_data = []

        try:
            for route in routes:
                origin = route['origin']
                destination = route['destination']
                print(f"\n--- Procesando ruta: {origin} -> {destination} ---")

                for departure_date in dates_to_scrape:
                    success = await perform_search(page, origin, destination, departure_date)

                    if success:
                        current_flights = await extract_flight_data(
                            page, origin, destination, departure_date, target_programs, run_timestamp_utc
                        )
                        all_flights_data.extend(current_flights)

                    await page.wait_for_timeout(500)  # Pausa de cortesía

        except Exception as e:
            print(f"Ocurrió un error grave durante el scraping principal: {e}")

        finally:
            await browser.close()
            print("Navegador cerrado.")

    final_output = {
        "run_timestamp_utc": run_timestamp_utc,
        "origin_dest_pairs": all_flights_data
    }

    print(
        f"\nPROCESO FINALIZADO. Resultados totales recolectados: {len(all_flights_data)}")

    # Para test locales
    if final_output["origin_dest_pairs"]:

        output_dir = 'output'

        try:
            os.makedirs(output_dir, exist_ok=True)
        except Exception as e:
            print(
                f"❌ ERROR al crear la carpeta '{output_dir}': {e}. Guardando en la raíz.")
            output_dir = '.'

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

    # LLAMADA A LA ENTREGA DE GOOGLE DRIVE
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

    try:
        asyncio.run(run_scraper_async(run_timestamp_utc))
    except KeyboardInterrupt:
        print("\nEjecución interrumpida por el usuario.")
