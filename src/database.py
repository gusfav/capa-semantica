"""
database.py

Punto de acceso unico a la capa de base de datos.

Todos los modulos de la aplicacion (agent.py, technical_graph_builder.py,
mapping_hypothesis_builder.py, app.py) deben importar SOLO desde aqui.
Nunca deben importar directamente desde src/adapters/*.

Uso:
    from src.database import get_db

    db = get_db()
    metadata = db.get_schema_metadata()
    result   = db.run_sql("SELECT * FROM customers")

Para cambiar el motor de base de datos:
    1. Crear src/adapters/postgres_adapter.py implementando DatabaseAdapter.
    2. Cambiar ACTIVE_ADAPTER en este archivo.
    3. Nada mas cambia en el resto de la aplicacion.
"""

from src.db_interface import DatabaseAdapter
from src.adapters.duckdb_adapter import DuckDBAdapter

# ------------------------------------------------------------------
# Registro de adaptadores disponibles
#
# Para agregar un motor nuevo:
#   1. Implementar DatabaseAdapter en src/adapters/<nombre>_adapter.py
#   2. Importarlo aqui y agregarlo al registro
#   3. Cambiar ACTIVE_ADAPTER al nombre del nuevo motor
# ------------------------------------------------------------------

_ADAPTERS: dict[str, type[DatabaseAdapter]] = {
    "duckdb": DuckDBAdapter,
    # "postgres": PostgresAdapter,   # ejemplo futuro
    # "sqlite":   SQLiteAdapter,     # ejemplo futuro
    # "snowflake": SnowflakeAdapter, # ejemplo futuro
}

# Motor activo. Cambiar esta linea para usar otro adaptador.
ACTIVE_ADAPTER = "duckdb"

# ------------------------------------------------------------------
# Singleton
# ------------------------------------------------------------------

_instance: DatabaseAdapter | None = None


def get_db() -> DatabaseAdapter:
    """
    Retorna la instancia unica del adaptador activo.

    El singleton se crea la primera vez que se llama a get_db().
    Si ACTIVE_ADAPTER cambia en tests o configuracion externa,
    llamar a reset_db_instance() para forzar la recreacion.
    """
    global _instance

    if _instance is None:
        adapter_class = _ADAPTERS.get(ACTIVE_ADAPTER)
        if adapter_class is None:
            registered = ", ".join(_ADAPTERS.keys())
            raise ValueError(
                f"Adaptador '{ACTIVE_ADAPTER}' no registrado. "
                f"Disponibles: {registered}"
            )
        _instance = adapter_class()

    return _instance


def reset_db_instance() -> None:
    """
    Fuerza la recreacion del singleton en la proxima llamada a get_db().

    Util en tests o cuando se cambia ACTIVE_ADAPTER en runtime.
    """
    global _instance
    _instance = None
