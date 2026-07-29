"""
adapters/oxigraph_adapter.py

Implementacion de GraphStoreAdapter usando Oxigraph (pyoxigraph).

Todo lo especifico de Oxigraph vive aqui:
- import pyoxigraph
- manejo del directorio del store en disco
- conversion entre tipos RDFLib/strings y tipos Oxigraph nativos

Para migrar a otro triple store (Jena Fuseki, Stardog, etc.) basta con
crear un nuevo adaptador en src/adapters/ e implementar GraphStoreAdapter.

Persistencia:
- El store se guarda en GRAPH_STORE_DIR (semantic/oxigraph_store/).
- Si el directorio no existe se crea automaticamente.
- Si se pasa path=None, usa un store in-memory (util para tests).

Logs de ingestión:
- Cada triple propuesto se evalúa individualmente.
- Se loguea el estado (ingested/skipped) y el racional de la decisión.
- Al final se loguea un resumen: N ingested, M skipped.
"""

import logging
from io import BytesIO
from pathlib import Path

import pyoxigraph
from pyoxigraph import (
    Store,
    Triple,
    NamedNode,
    BlankNode,
    Literal,
    DefaultGraph,
)

from src.graph_interface import GraphStoreAdapter

logger = logging.getLogger(__name__)

GRAPH_STORE_DIR = Path("semantic/oxigraph_store")


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _term_to_str(term) -> str:
    """Convierte un termino Oxigraph a string legible."""
    if isinstance(term, NamedNode):
        return term.value
    if isinstance(term, BlankNode):
        return f"_:{term.value}"
    if isinstance(term, Literal):
        return term.value
    return str(term)


def rdflib_literal_from_oxigraph(lit: Literal):
    """
    Convierte un pyoxigraph.Literal a rdflib.Literal preservando
    datatype y language tag.
    """
    from rdflib import Literal as RDFLibLiteral, URIRef

    datatype = URIRef(lit.datatype.value) if lit.datatype else None
    language = lit.language if lit.language else None

    if language:
        return RDFLibLiteral(lit.value, lang=language)
    if datatype:
        return RDFLibLiteral(lit.value, datatype=datatype)
    return RDFLibLiteral(lit.value)


def _parse_turtle_to_triples(turtle_str: str) -> list[Triple]:
    """
    Parsea un string Turtle y retorna la lista de Triple de Oxigraph.

    Usa un store temporal in-memory para el parseo.
    """
    tmp = Store()
    tmp.bulk_load(BytesIO(turtle_str.encode("utf-8")), "text/turtle")
    return [quad.triple for quad in tmp]


def _build_ingest_report(
    new_triples: list[Triple],
    existing_fn,          # callable(Triple) -> bool
    write_fn,             # callable(Triple) -> None
) -> dict:
    """
    Evalua cada triple propuesto, decide si ingerirlo o skipearlo,
    lo escribe si corresponde, y construye el IngestReport con logs.

    Args:
        new_triples:  triples parseados del Turtle entrante.
        existing_fn:  funcion que retorna True si el triple ya esta en el store.
        write_fn:     funcion que escribe un triple en el store.

    Returns:
        IngestReport con campos: ingested, skipped, triples.
    """
    ingested = 0
    skipped = 0
    triple_logs = []

    for triple in new_triples:
        s_str = _term_to_str(triple.subject)
        p_str = _term_to_str(triple.predicate)
        o_str = _term_to_str(triple.object)

        if existing_fn(triple):
            skipped += 1
            rationale = (
                f"Triple ya existe en el store — "
                f"sujeto='{s_str}', predicado='{p_str}', objeto='{o_str}'. "
                f"No se sobreescribe para preservar la version aprobada."
            )
            status = "skipped"
        else:
            write_fn(triple)
            ingested += 1
            rationale = (
                f"Triple nuevo ingerido — "
                f"sujeto='{s_str}', predicado='{p_str}', objeto='{o_str}'."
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
        log_fn(
            "[graph-ingest] %s | s=%-60s | p=%-50s | o=%s",
            status.upper(), s_str, p_str, o_str,
        )
        logger.debug("[graph-ingest] rationale: %s", rationale)

    logger.info(
        "[graph-ingest] summary — ingested: %d  skipped: %d  total: %d",
        ingested, skipped, ingested + skipped,
    )

    return {
        "ingested": ingested,
        "skipped":  skipped,
        "triples":  triple_logs,
    }


# ---------------------------------------------------------------------------
# Adaptador
# ---------------------------------------------------------------------------

class OxigraphAdapter(GraphStoreAdapter):
    """
    Adaptador Oxigraph con persistencia en disco.

    El store vive en semantic/oxigraph_store/ y sobrevive reinicios.
    Todos los triples se escriben en el grafo por defecto (DefaultGraph).
    """

    def __init__(self, store_path: Path | str | None = GRAPH_STORE_DIR):
        if store_path is None:
            # Store in-memory — util para tests.
            self._store = Store()
            self._path = None
            logger.info("[graph-store/oxigraph] store in-memory inicializado.")
        else:
            self._path = Path(store_path)
            self._store = self._open_store()

    def _open_store(self) -> Store:
        """
        Abre el store en disco.

        Si el directorio esta corrupto (MANIFEST o SST faltantes),
        lo borra y crea uno nuevo limpio en lugar de crashear.
        """
        import gc
        import shutil

        self._path.mkdir(parents=True, exist_ok=True)
        try:
            store = Store(str(self._path))
            logger.info(
                "[graph-store/oxigraph] store en disco abierto: %s", self._path
            )
            return store
        except RuntimeError as exc:
            logger.warning(
                "[graph-store/oxigraph] store corrupto, se recrea desde cero. "
                "Error original: %s", exc
            )
            # Liberar cualquier referencia antes de borrar.
            gc.collect()
            shutil.rmtree(self._path, ignore_errors=True)
            self._path.mkdir(parents=True, exist_ok=True)
            store = Store(str(self._path))
            logger.info(
                "[graph-store/oxigraph] store recreado en disco: %s", self._path
            )
            return store

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """
        Vacia el store.

        Para store en disco: borra el directorio y lo recrea.
        Para store in-memory: crea uno nuevo.

        El lock de Oxigraph se libera cuando el objeto Store es destruido.
        Por eso se hace self._store = None antes de borrar el directorio,
        para forzar que Python libere el lock antes del rmtree.
        """
        if self._path is not None:
            import gc
            import shutil

            # 1. Soltar el lock liberando la referencia al Store.
            self._store = None
            gc.collect()

            # 2. Ahora es seguro borrar el directorio.
            shutil.rmtree(self._path, ignore_errors=True)
            self._path.mkdir(parents=True, exist_ok=True)

            # 3. Recrear el store limpio.
            self._store = Store(str(self._path))
            logger.info(
                "[graph-store/oxigraph] store reseteado en disco: %s", self._path
            )
        else:
            self._store = Store()
            logger.info("[graph-store/oxigraph] store in-memory reseteado.")

    # ------------------------------------------------------------------
    # Escritura
    # ------------------------------------------------------------------

    def ingest_turtle(self, turtle_str: str) -> dict:
        """
        Parsea el Turtle entrante y compara triple a triple contra el store.

        - Triple existente (mismo s, p, o exacto) → skipped, no se toca.
        - Triple nuevo → se escribe en el store + log INFO.

        El IngestReport incluye cada triple con su status y racional.
        """
        try:
            new_triples = _parse_turtle_to_triples(turtle_str)
        except Exception as exc:
            logger.error("[graph-store/oxigraph] error parseando Turtle: %s", exc)
            raise

        store = self._store

        def triple_exists(triple: Triple) -> bool:
            # Oxigraph: quads_for_pattern con graph=DefaultGraph()
            return any(
                True
                for _ in store.quads_for_pattern(
                    triple.subject,
                    triple.predicate,
                    triple.object,
                    DefaultGraph(),
                )
            )

        def write_triple(triple: Triple) -> None:
            store.add(pyoxigraph.Quad(
                triple.subject,
                triple.predicate,
                triple.object,
                DefaultGraph(),
            ))

        return _build_ingest_report(new_triples, triple_exists, write_triple)

    def remove_nodes_by_label(self, label: str) -> int:
        """
        Borra todos los nodos del tipo ex:<label> y todos sus triples asociados.

        Primero identifica los sujetos que tienen rdf:type ex:<label>,
        luego elimina todos los quads donde ese sujeto aparece como sujeto.
        """
        type_pred   = NamedNode("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")
        type_object = NamedNode(f"http://example.com/semantic-layer#{label}")

        subjects = {
            quad.triple.subject
            for quad in self._store.quads_for_pattern(None, type_pred, type_object, None)
        }

        count = 0
        for subj in subjects:
            to_remove = list(self._store.quads_for_pattern(subj, None, None, None))
            for quad in to_remove:
                self._store.remove(quad)
            count += 1

        logger.info(
            "[graph-store/oxigraph] remove_nodes_by_label :%s — %d nodos eliminados",
            label, count,
        )
        return count

    def remove_predicate(self, predicate_uri: str) -> int:
        """
        Borra todos los triples que usen predicate_uri como predicado.

        Se usa antes de reingerir un grafo actualizado para garantizar
        que propiedades como ex:sqlRule no queden como duplicados viejos.
        """
        predicate = NamedNode(predicate_uri)
        to_remove = list(
            self._store.quads_for_pattern(None, predicate, None, None)
        )
        for quad in to_remove:
            self._store.remove(quad)
        count = len(to_remove)
        logger.info(
            "[graph-store/oxigraph] remove_predicate <%s> — %d triples eliminados",
            predicate_uri, count,
        )
        return count

    # ------------------------------------------------------------------
    # Lectura
    # ------------------------------------------------------------------

    def node_exists(self, uri: str) -> bool:
        """
        True si el URI tiene al menos un triple como sujeto en el store.
        """
        node = NamedNode(uri)
        return any(
            True
            for _ in self._store.quads_for_pattern(node, None, None, None)
        )

    def query_sparql(self, sparql_str: str) -> list[dict]:
        """
        Ejecuta SPARQL SELECT y retorna lista de dicts variable -> valor str.

        Variables sin binding en una fila se omiten del dict.
        """
        results = self._store.query(sparql_str)
        output = []
        for row in results:
            row_dict = {}
            for var, val in zip(results.variables, row):
                if val is not None:
                    # var es pyoxigraph.Variable — usar .value para el nombre
                    key = var.value if hasattr(var, "value") else str(var)
                    row_dict[key] = _term_to_str(val)
            output.append(row_dict)
        return output

    def export_turtle(self) -> str:
        """
        Serializa el grafo por defecto del store a Turtle.

        pyoxigraph.Store.dump() requiere formato de dataset (N-Quads/N-TriG).
        Para Turtle usamos rdflib como serializador: cargamos los triples del
        grafo por defecto en un Graph temporal y serializamos.
        """
        from rdflib import ConjunctiveGraph as RDFLibGraph, URIRef, Literal, BNode

        g = RDFLibGraph()
        for quad in self._store.quads_for_pattern(None, None, None, DefaultGraph()):
            triple = quad.triple
            # reconstruir sujeto
            s = triple.subject
            if isinstance(s, NamedNode):
                s_rdf = URIRef(s.value)
            else:
                s_rdf = BNode(s.value)
            # predicado siempre NamedNode
            p_rdf = URIRef(triple.predicate.value)
            # objeto
            o = triple.object
            if isinstance(o, NamedNode):
                o_rdf = URIRef(o.value)
            elif isinstance(o, Literal):
                o_rdf = rdflib_literal_from_oxigraph(o)
            else:
                o_rdf = BNode(o.value)
            g.add((s_rdf, p_rdf, o_rdf))

        return g.serialize(format="turtle")
