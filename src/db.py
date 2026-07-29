"""
db.py

Capa de compatibilidad: delega todo a src/database.py (get_db()).

Ningun modulo fuera de src/adapters/ debe importar duckdb directamente.
Este archivo existe para que los imports historicos sigan funcionando
sin cambios mientras la migracion a la nueva interfaz se completa.

Si en algun momento todos los consumidores importan directamente
desde src/database.py, este archivo puede eliminarse.

Funciones publicas (sin cambios en la firma):
    reset_database()
    load_csv_into_duckdb(csv_path) -> dict
    initialize_database() -> dict
    get_schema_metadata() -> list[dict]
    run_sql(sql) -> DataFrame
"""

from pathlib import Path

from src.database import get_db

DATA_DIR = Path("data")


def reset_database() -> None:
    """Borra la base de datos activa. Los archivos CSV no se tocan."""
    get_db().reset()


def load_csv_into_duckdb(csv_path) -> dict:
    """
    Carga un unico CSV como tabla nueva.

    Retorna:
        {"status": "loaded",          "table_name": str, "rows": int}
        {"status": "already_exists",  "table_name": str}
    """
    return get_db().load_csv(Path(csv_path))


def initialize_database() -> dict:
    """
    Carga (CREATE OR REPLACE) todos los CSV de data/ en la base de datos.

    Usado en reset completo. Retorna el technical_profile generado.
    """
    return get_db().load_all_csvs(DATA_DIR)


def get_schema_metadata() -> list[dict]:
    """
    Devuelve metadata tecnica enriquecida de todas las tablas.

    Ver contrato completo en src/db_interface.py.
    """
    return get_db().get_schema_metadata()


def run_sql(sql: str):
    """Ejecuta SQL y retorna un pandas DataFrame."""
    return get_db().run_sql(sql)


if __name__ == "__main__":
    profile = initialize_database()
    print("Database initialized")
    print(profile)
