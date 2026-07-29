"""
adapters/rdflib_adapter.py

Implementacion in-memory de GraphStoreAdapter usando RDFLib.

Rol en el proyecto:
- Fallback cuando Oxigraph no esta disponible.
- Backend de tests (no requiere disco).
- Permite arrancar la app sin instalar pyoxigraph.

Limitaciones vs Oxigraph:
- El grafo vive en RAM: se pierde al reiniciar la aplicacion.
- No persiste en disco por si mismo.
- SPARQL ejecutado por rdflib (mas lento en grafos grandes).
"""

import logging
from io import StringIO

from rdflib import ConjunctiveGraph, URIRef
from rdflib.exceptions import ParserError

from src.graph_interface import GraphStoreAdapter

logger = logging.getLogger(__name__)


def _triple_to_strings(s, p, o) -> tuple[str, str, str]:
    """Convierte un triple RDFLib a tupla de strings legibles."""
    return str(s), str(p), str(o)


def _build_ingest_report(
    new_triples: list[tuple],
    existing_triples: set[tuple],
) -> dict:
    """
    Construye el IngestReport comparando nuevos triples contra existentes.

    Genera un racional legible por triple que explica la decision tomada.

    Args:
        new_triples:      lista de (s, p, o) parseados del Turtle entrante.
        existing_triples: set de (s_str, p_str, o_str) ya en el store.

    Returns:
        IngestReport con campos: ingested, skipped, triples.
    """
    ingested = 0
    skipped = 0
    triple_logs = []

    for s, p, o in new_triples:
        s_str, p_str, o_str = _triple_to_strings(s, p, o)
        key = (s_str, p_str, o_str)

        if key in existing_triples:
            skipped += 1
            rationale = (
                f"Triple ya existe en el store con el mismo sujeto "
                f"'{s_str}', predicado '{p_str}' y objeto '{o_str}'. "
                f"No se sobreescribe."
            )
            status = "skipped"
        else:
            ingested += 1
            rationale = (
                f"Triple nuevo. Sujeto='{s_str}', "
                f"predicado='{p_str}', objeto='{o_str}'. "
                f"Ingerido correctamente."
            )
            status = "ingested"

        triple_logs.append({
            "subject":   s_str,
            "predicate": p_str,
            "object":    o_str,
            "status":    status,
            "rationale": rationale,
        })

        log_fn = logger.debug if status == "skipped" else logger.info
        log_fn("[graph-ingest] %s | %s | %s | %s", status.upper(), s_str, p_str, o_str)
        logger.debug("[graph-ingest] rationale: %s", rationale)

    logger.info(
        "[graph-ingest] summary: %d ingested, %d skipped, %d total",
        ingested, skipped, ingested + skipped,
    )

    return {
        "ingested": ingested,
        "skipped":  skipped,
        "triples":  triple_logs,
    }


class RDFLibAdapter(GraphStoreAdapter):
    """
    Adaptador RDFLib in-memory.

    Usa un ConjunctiveGraph para poder parsear multiples grafos nombrados
    y consultarlos con SPARQL desde un solo punto.
    """

    def __init__(self):
        self._graph = ConjunctiveGraph()

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Recrea el grafo en memoria desde cero."""
        self._graph = ConjunctiveGraph()
        logger.info("[graph-store/rdflib] store reseteado (in-memory).")

    # ------------------------------------------------------------------
    # Escritura
    # ------------------------------------------------------------------

    def ingest_turtle(self, turtle_str: str) -> dict:
        """
        Parsea el Turtle entrante y compara triple a triple contra el store.

        Triples nuevos se escriben; existentes se loguean como skipped.
        """
        # Parsear el Turtle entrante en un grafo temporal.
        incoming = ConjunctiveGraph()
        try:
            incoming.parse(StringIO(turtle_str), format="turtle")
        except ParserError as exc:
            logger.error("[graph-store/rdflib] error parseando Turtle: %s", exc)
            raise

        # Snapshot de triples actuales para comparacion O(1).
        existing = {
            _triple_to_strings(s, p, o)
            for s, p, o in self._graph
        }

        new_triples = list(incoming)
        report = _build_ingest_report(new_triples, existing)

        # Escribir solo los triples nuevos.
        for entry in report["triples"]:
            if entry["status"] == "ingested":
                self._graph.add((
                    URIRef(entry["subject"]),
                    URIRef(entry["predicate"]),
                    # objeto puede ser URIRef o Literal; reconstruimos desde
                    # el grafo temporal buscando el triple original.
                    _find_object(incoming, entry["subject"], entry["predicate"]),
                ))

        return report

    def remove_nodes_by_label(self, label: str) -> int:
        """
        Borra todos los triples donde el objeto de rdf:type sea el label dado.
        En rdflib no hay labels nativos — se elimina por tipo RDF.
        """
        from rdflib import URIRef
        from rdflib.namespace import RDF

        type_uri = URIRef(f"http://example.com/semantic-layer#{label}")
        subjects = list(self._graph.subjects(RDF.type, type_uri))
        count = 0
        for subj in subjects:
            triples = list(self._graph.triples((subj, None, None)))
            for triple in triples:
                self._graph.remove(triple)
            count += 1
        logger.info(
            "[graph-store/rdflib] remove_nodes_by_label :%s — %d nodos eliminados",
            label, count,
        )
        return count

    def remove_predicate(self, predicate_uri: str) -> int:
        """Borra todos los triples con ese predicado."""
        p = URIRef(predicate_uri)
        to_remove = list(self._graph.triples((None, p, None)))
        for triple in to_remove:
            self._graph.remove(triple)
        count = len(to_remove)
        logger.info(
            "[graph-store/rdflib] remove_predicate <%s> — %d triples eliminados",
            predicate_uri, count,
        )
        return count

    # ------------------------------------------------------------------
    # Lectura
    # ------------------------------------------------------------------

    def node_exists(self, uri: str) -> bool:
        """True si el URI aparece como sujeto en al menos un triple."""
        uri_ref = URIRef(uri)
        return (uri_ref, None, None) in self._graph

    def query_sparql(self, sparql_str: str) -> list[dict]:
        """Ejecuta SPARQL SELECT y retorna lista de dicts variable->valor."""
        results = self._graph.query(sparql_str)
        output = []
        for row in results:
            row_dict = {}
            for var in results.vars:
                val = getattr(row, str(var), None)
                if val is not None:
                    row_dict[str(var)] = str(val)
            output.append(row_dict)
        return output

    def export_turtle(self) -> str:
        """Serializa todo el store a Turtle."""
        return self._graph.serialize(format="turtle")


# ---------------------------------------------------------------------------
# Helper privado
# ---------------------------------------------------------------------------

def _find_object(graph: ConjunctiveGraph, subject_str: str, predicate_str: str):
    """
    Recupera el objeto RDFLib original (URIRef o Literal) desde el grafo
    temporal, dado subject y predicate como strings.

    Necesario para preservar el tipo correcto (Literal con datatype, lang, etc.)
    al escribir en el store principal.
    """
    s = URIRef(subject_str)
    p = URIRef(predicate_str)
    for _, _, o in graph.triples((s, p, None)):
        return o
    return URIRef(predicate_str)  # fallback defensivo
