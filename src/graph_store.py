"""
graph_store.py

Punto de acceso unico a la capa de base de grafos.

Todos los modulos de la aplicacion (semantic_graph.py, rdf_builder.py,
mapping_hypothesis_builder.py, app.py) deben importar SOLO desde aqui.
Nunca deben importar directamente desde src/adapters/*.

Uso:
    from src.graph_store import get_graph_store

    gs = get_graph_store()
    report = gs.ingest_turtle(turtle_str)
    results = gs.query_sparql(sparql_str)
    exists  = gs.node_exists("http://example.com/semantic-layer#DeudaVencida")

Para cambiar el triple store:
    1. Crear src/adapters/<nombre>_adapter.py implementando GraphStoreAdapter.
    2. Importarlo aqui y agregarlo al registro _ADAPTERS.
    3. Cambiar ACTIVE_GRAPH_STORE al nombre del nuevo store.
    4. Nada mas cambia en el resto de la aplicacion.

Fallback automatico:
    Si pyoxigraph no esta instalado, el sistema cae automaticamente
    al adaptador rdflib (in-memory). Se loguea un warning.
"""

import logging

from src.graph_interface import GraphStoreAdapter

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# Registro de adaptadores disponibles
# ------------------------------------------------------------------

def _load_adapters() -> dict[str, type[GraphStoreAdapter]]:
    """
    Carga los adaptadores disponibles de forma lazy.

    Si pyoxigraph no esta instalado, oxigraph no se registra
    y el sistema usa rdflib como fallback sin romper el arranque.
    """
    adapters: dict[str, type[GraphStoreAdapter]] = {}

    # RDFLib siempre disponible (ya es dependencia del proyecto).
    from src.adapters.rdflib_adapter import RDFLibAdapter
    adapters["rdflib"] = RDFLibAdapter

    # Oxigraph: registrar solo si pyoxigraph esta instalado.
    try:
        from src.adapters.oxigraph_adapter import OxigraphAdapter
        adapters["oxigraph"] = OxigraphAdapter
    except ImportError:
        logger.warning(
            "[graph-store] pyoxigraph no esta instalado. "
            "El adaptador 'oxigraph' no esta disponible. "
            "Instalar con: pip install pyoxigraph"
        )

    # Neo4j: registrar solo si el driver esta instalado y Neo4j esta corriendo.
    try:
        from src.adapters.neo4j_adapter import Neo4jAdapter
        adapters["neo4j"] = Neo4jAdapter
    except ImportError:
        logger.warning(
            "[graph-store] neo4j driver no esta instalado. "
            "El adaptador 'neo4j' no esta disponible. "
            "Instalar con: pip install neo4j"
        )
    except Exception as exc:
        logger.warning(
            "[graph-store] Neo4j no disponible: %s. "
            "Verificar que Neo4j Desktop este corriendo.",
            exc,
        )

    return adapters


# Motor activo. Cambiar esta linea para usar otro store.
ACTIVE_GRAPH_STORE = "neo4j"

# ------------------------------------------------------------------
# Singleton
# ------------------------------------------------------------------

_instance: GraphStoreAdapter | None = None


def get_graph_store() -> GraphStoreAdapter:
    """
    Retorna la instancia unica del adaptador de grafos activo.

    Si ACTIVE_GRAPH_STORE no esta disponible (ej: pyoxigraph no instalado),
    cae automaticamente a 'rdflib' con un warning.

    Llamar a reset_graph_store_instance() para forzar recreacion.
    """
    global _instance

    if _instance is None:
        adapters = _load_adapters()
        adapter_name = ACTIVE_GRAPH_STORE

        if adapter_name not in adapters:
            fallback = "rdflib"
            logger.warning(
                "[graph-store] Adaptador '%s' no disponible. "
                "Usando fallback '%s'.",
                adapter_name, fallback,
            )
            adapter_name = fallback

        adapter_class = adapters[adapter_name]
        _instance = adapter_class()
        logger.info(
            "[graph-store] Adaptador activo: %s", type(_instance).__name__
        )

    return _instance


def reset_graph_store_instance() -> None:
    """
    Fuerza la recreacion del singleton en la proxima llamada a get_graph_store().

    Util en tests o cuando se cambia ACTIVE_GRAPH_STORE en runtime.
    """
    global _instance
    _instance = None
    logger.info("[graph-store] instancia reseteada.")
