"""
graph_interface.py

Contrato abstracto (ABC) que define lo que cualquier adaptador de base de
grafos debe implementar para integrarse con esta aplicacion.

Diseño:
- Ningun modulo fuera de src/adapters/ importa oxigraph, rdflib, etc.
- Todo el codigo de aplicacion (semantic_graph.py, rdf_builder.py, etc.)
  trabaja contra esta interfaz.
- Para soportar un nuevo store basta con crear un adaptador que implemente
  GraphStoreAdapter y registrarlo en src/graph_store.py.

Modelo de datos:
- El store maneja triples RDF (sujeto, predicado, objeto).
- El formato de intercambio principal es Turtle (str).
- Las consultas se expresan en SPARQL SELECT.

Contratos de retorno:

  ingest_turtle(turtle_str) -> IngestReport
    {
      "ingested":  int,           # triples nuevos escritos
      "skipped":   int,           # triples que ya existian
      "triples": [
        {
          "subject":   str,
          "predicate": str,
          "object":    str,
          "status":    "ingested" | "skipped",
          "rationale": str        # por que se tomo esa decision
        }
      ]
    }

  node_exists(uri) -> bool

  query_sparql(sparql_str) -> list[dict]
    cada dict mapea nombre_variable -> valor_str

  export_turtle() -> str

  reset() -> None
"""

from abc import ABC, abstractmethod


class GraphStoreAdapter(ABC):
    """
    Interfaz generica de base de grafos para la capa semantica.

    Cualquier triple store que quiera integrarse debe subclasear esta clase
    e implementar todos los metodos abstractos.
    """

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    @abstractmethod
    def reset(self) -> None:
        """Vacia el store completamente."""

    # ------------------------------------------------------------------
    # Escritura
    # ------------------------------------------------------------------

    @abstractmethod
    def ingest_turtle(self, turtle_str: str) -> dict:
        """
        Parsea un string Turtle e ingiere sus triples en el store.

        Para cada triple:
        - Si el triple exacto ya existe en el store: status='skipped'.
        - Si es nuevo: se escribe y status='ingested'.

        Retorna un IngestReport (ver formato en el docstring del modulo).
        """

    @abstractmethod
    def remove_predicate(self, predicate_uri: str) -> int:
        """
        Borra del store todos los triples que usen el predicado dado.

        Util para hacer upsert de propiedades como ex:sqlRule antes de
        reingerir un grafo actualizado.

        Retorna la cantidad de triples eliminados.
        """

    @abstractmethod
    def remove_nodes_by_label(self, label: str) -> int:
        """
        Borra del store todos los nodos que tengan el label dado,
        incluyendo sus propiedades y relaciones.

        Util para limpiar un tipo de nodo completo antes de reingerir
        una version actualizada (ej: limpiar :Table antes de reingestar
        el grafo tecnico, o :StandardBusinessConcept antes de reingestar
        el grafo de negocio).

        Retorna la cantidad de nodos eliminados.
        """

    # ------------------------------------------------------------------
    # Lectura
    # ------------------------------------------------------------------

    @abstractmethod
    def node_exists(self, uri: str) -> bool:
        """
        Retorna True si el URI ya tiene al menos un triple en el store
        (como sujeto o como objeto).
        """

    @abstractmethod
    def query_sparql(self, sparql_str: str) -> list[dict]:
        """
        Ejecuta una SPARQL SELECT y retorna los resultados como lista de dicts.

        Cada dict mapea nombre_variable (str) -> valor (str).
        Variables sin binding en una fila se omiten del dict.
        """

    @abstractmethod
    def export_turtle(self) -> str:
        """
        Serializa todo el contenido del store a formato Turtle.

        Util para debug, backup y para alimentar sistemas externos.
        """
