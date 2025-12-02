import os
import json
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from io import BytesIO

# ----------------------------------------------------------------------
# CONSTANTES DE CONFIGURACIÓN (¡AJUSTAR ESTOS VALORES!)
# ----------------------------------------------------------------------

# Alcances (Scopes) necesarios para la escritura en Drive
SCOPES = ['https://www.googleapis.com/auth/drive.file']
# Archivo de credenciales
SERVICE_ACCOUNT_FILE = 'config/service_account.json'
# ID de la carpeta de Google Drive de destino
DRIVE_FOLDER_ID = 'REEMPLAZAR_CON_ID_DE_CARPETA_REAL'

# ----------------------------------------------------------------------
# Funciones de Autenticación y Subida
# ----------------------------------------------------------------------


def authenticate_drive_service():
    """
    Autentica la Cuenta de Servicio y construye el objeto de servicio de Drive.
    """
    try:
        base_dir = os.path.dirname(os.path.dirname(__file__))
        credentials_path = os.path.join(base_dir, SERVICE_ACCOUNT_FILE)

        creds = service_account.Credentials.from_service_account_file(
            credentials_path, scopes=SCOPES
        )
        return build('drive', 'v3', credentials=creds)
    except FileNotFoundError:
        print(
            f"ERROR: Archivo de credenciales de Google no encontrado en {SERVICE_ACCOUNT_FILE}.")
        return None
    except Exception as e:
        print(f"ERROR en la autenticación de Google Drive: {e}")
        return None


def deliver_json_to_drive(run_timestamp_utc, final_output_data):
    """
    Serializa el objeto de datos en JSON y lo sube a la carpeta de Google Drive.
    """
    service = authenticate_drive_service()
    if not service:
        print("Fallo la entrega a Google Drive debido a un error de autenticación.")
        return

    # 1. Definir el nombre del archivo
    timestamp_formatted = run_timestamp_utc.replace(
        'T', '_').replace(':', '').replace('-', '').replace('Z', '')
    file_name = f"seats_aero_scrape_{timestamp_formatted}_utc.json"

    # 2. Serializar el objeto de datos
    json_data = json.dumps(final_output_data, indent=2)

    # 3. Preparar la carga en memoria
    file_content = BytesIO(json_data.encode('utf-8'))
    media = MediaIoBaseUpload(
        file_content, mimetype='application/json', resumable=True)

    # 4. Metadatos del archivo
    file_metadata = {
        'name': file_name,
        'parents': [DRIVE_FOLDER_ID],
        'mimeType': 'application/json'
    }

    # 5. Ejecutar la subida
    try:
        service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id'
        ).execute()

        print(f"\n✅ ENTREGA EXITOSA a Google Drive: {file_name}")

    except Exception as e:
        print(f"❌ ERROR al subir el archivo JSON a Google Drive: {e}")
