"""
db_interface.py

Contrato abstracto (ABC) que define lo que cualquier adaptador de base de datos
debe implementar para integrarse con esta aplicacion.

Diseño:
- Ningún módulo fuera de src/adapters/ importa duckdb, psycopg2, sqlalchemy, etc.
- Todo el código de aplicación (agent.py, technical_graph_builder.py, app.py)
  trabaja contra esta interfaz.
- Para soportar una nueva base de datos basta con crear un nuevo adaptador
  que implemente DatabaseAdapter y registrarlo en src/database.py.

Contrato de datos (schema metadata):
  get_schema_metadata() devuelve:
  [
    {
      "table": str,
      "table_comment": str,
      "row_count": int | None,
      "columns": [
        {
          "name": str,
          "data_type": str,
          "comment": str,
          "data_quality_note": str,
          "semantic_hint": str,
          "null_count": int | None,
          "distinct_count": int | None,
          "sample_values": list,
          "min_value": any,
          "max_value": any,
        }
      ]
    }
  ]
"""

from abc import ABC, abstractmethod
from pathlib import Path


class DatabaseAdapter(ABC):
    """
    Interfaz generica de base de datos para la capa semantica.

    Cualquier motor de base de datos que quiera integrarse debe subclasear
    esta clase e implementar todos los metodos abstractos.
    """

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    @abstractmethod
    def reset(self) -> None:
        """
        Elimina la base de datos y todos sus datos persistidos.

        Los archivos fuente (CSV, etc.) no deben tocarse.
        """

    # ------------------------------------------------------------------
    # Carga de datos
    # ------------------------------------------------------------------

    @abstractmethod
    def load_csv(self, csv_path: Path) -> dict:
        """
        Carga un unico CSV como nueva tabla.

        Debe respetar la semantica de no-sobreescritura:
        si la tabla ya existe retorna {"status": "already_exists", "table_name": str}
        sin modificar nada.

        Retorna:
            {
                "status":     "loaded" | "already_exists",
                "table_name": str,
                "rows":       int      # solo si status == "loaded"
            }
        """

    @abstractmethod
    def load_all_csvs(self, data_dir: Path) -> dict:
        """
        Carga (o recarga con OR REPLACE) todos los CSV de un directorio.

        Util para reset completo / inicializacion masiva.

        Retorna el technical_profile generado.
        """

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------

    @abstractmethod
    def get_schema_metadata(self) -> list[dict]:
        """
        Devuelve metadata tecnica enriquecida de todas las tablas.

        Ver formato en el docstring del modulo.
        """

    @abstractmethod
    def run_sql(self, sql: str):
        """
        Ejecuta SQL y retorna un pandas DataFrame.
        """
