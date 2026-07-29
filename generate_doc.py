"""
Genera documentacion_demo_capa_semantica_actualizada.docx con todo el detalle
de la arquitectura, flujo gobernado, modulos y decisiones de diseño.
"""

from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


def shade_paragraph(paragraph, fill="F2F2F2"):
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    pPr.append(shd)


def add_code(doc, text, fill="EFEFEF"):
    p = doc.add_paragraph()
    shade_paragraph(p, fill)
    run = p.add_run(text)
    run.font.name = "Courier New"
    run.font.size = Pt(8.5)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.space_before = Pt(2)
    return p


def add_table(doc, headers, rows, col_widths=None):
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        p = hdr[i].paragraphs[0]
        p.clear()
        run = p.add_run(h)
        run.bold = True
        run.font.size = Pt(9)
    for r_idx, row in enumerate(rows):
        cells = table.rows[r_idx + 1].cells
        for c_idx, val in enumerate(row):
            cells[c_idx].text = str(val)
            for p in cells[c_idx].paragraphs:
                for run in p.runs:
                    run.font.size = Pt(9)
    if col_widths:
        for i, w in enumerate(col_widths):
            for row in table.rows:
                row.cells[i].width = Inches(w)
    doc.add_paragraph()


doc = Document()

style_normal = doc.styles["Normal"]
style_normal.font.name = "Calibri"
style_normal.font.size = Pt(10)

for level in range(1, 4):
    h = doc.styles[f"Heading {level}"]
    h.font.name = "Calibri"
    h.font.color.rgb = RGBColor(0x1F, 0x23, 0x28)
    h.font.size = Pt(16 - (level - 1) * 2)

# ── Portada ───────────────────────────────────────────────────────────────────
title = doc.add_heading("Demo Capa Semántica — Documentación Técnica", 0)
title.alignment = WD_ALIGN_PARAGRAPH.CENTER

sub = doc.add_paragraph(
    "Versión 3 — Incluye: flujo gobernado completo, Oxigraph, chunking, "
    "resolución de conflictos de reglas SQL, grafo cerrado, render de subgrafo vía mermaid.ink"
)
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
sub.runs[0].italic = True
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 1. PROPÓSITO
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("1. Propósito del proyecto", 1)
doc.add_paragraph(
    "Demo local de capa semántica aplicada a Text-to-SQL. Demuestra el valor de enriquecer "
    "un agente generador de SQL con conocimiento de negocio estructurado en un grafo RDF, "
    "comparado con un agente que solo accede a metadata técnica del DWH."
)

doc.add_heading("Pregunta de prueba principal", 2)
add_code(doc, "¿Cuál es la morosidad de clientes residenciales activos?")

doc.add_heading("SQL esperado con capa semántica", 2)
add_code(doc,
"""SELECT SUM(i.amount) AS morosidad
FROM customers c
JOIN invoices i ON c.customer_id = i.customer_id
WHERE c.customer_type = 'RESIDENTIAL'
  AND c.status = 'ACTIVE'
  AND i.status = 'UNPAID'
  AND i.due_date < CURRENT_DATE
  AND i.payment_plan_flag = false;""")
doc.add_paragraph("Resultado esperado con los datos de ejemplo: 10.000.")

doc.add_heading("Stack tecnológico", 2)
add_table(doc,
    ["Componente", "Tecnología"],
    [
        ["Interfaz de usuario", "Streamlit"],
        ["DWH local", "DuckDB"],
        ["Triple store (grafo RDF)", "Oxigraph (pyoxigraph) con fallback RDFLib in-memory"],
        ["Formato de intercambio RDF", "Turtle (.ttl)"],
        ["LLM", "ChatOpenAI gpt-4o-mini (temperatura 0)"],
        ["Orquestación LLM", "LangChain"],
        ["Extracción de documentos Word", "python-docx"],
        ["Consultas sobre el grafo", "SPARQL SELECT"],
        ["Render de subgrafos", "mermaid.ink API (SVG server-side)"],
    ],
    col_widths=[2.2, 4.0]
)

# ══════════════════════════════════════════════════════════════════════════════
# 2. ARQUITECTURA DE CAPAS
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("2. Arquitectura de capas", 1)
add_table(doc,
    ["Capa", "Responsabilidad", "Artefactos generados"],
    [
        ["Preparación técnica", "Cargar CSVs en DuckDB, profiling, grafo técnico", "demo.duckdb, technical_profile.json, technical_graph.ttl"],
        ["Preparación semántica", "Leer Word, extraer términos por term_label, revisar estándares", "business_graph.ttl, business_terms_review.json"],
        ["Gobierno de mappings", "Proponer mappings, aprobar, resolver conflictos, publicar al store", "mapping_hypotheses.json, published_semantic_graph.ttl, sql_rule_conflicts.json"],
        ["Ejecución", "Agente Text-to-SQL con grafo cerrado: bloquea si el concepto no está publicado", "(ninguno)"],
    ],
    col_widths=[1.8, 2.8, 2.6]
)
doc.add_paragraph(
    "La capa de base de datos y la capa de grafos están desacopladas mediante interfaces "
    "abstractas (ABC). Cambiar de DuckDB a Postgres, o de Oxigraph a Jena Fuseki, requiere "
    "solo crear el adaptador correspondiente y cambiar una constante."
)

# ══════════════════════════════════════════════════════════════════════════════
# 3. FLUJO GOBERNADO DETALLADO
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("3. Flujo gobernado — detalle de cada paso", 1)
doc.add_paragraph(
    "El flujo es lineal y gobernado. Ningún artefacto llega al agente sin aprobación humana. "
    "Todo se ejecuta desde la UI de Streamlit."
)

doc.add_heading("Paso 1 — Cargar CSVs en DuckDB", 2)
doc.add_paragraph(
    "El usuario sube CSVs con el file_uploader. Cada archivo se guarda en data/ y se carga "
    "en DuckDB usando CREATE TABLE (sin OR REPLACE). Si la tabla ya existe se avisa sin "
    "sobreescribir. Se puede cargar en batches adicionales en sesiones posteriores."
)
doc.add_paragraph(
    "Al cargar se ejecuta el profiling técnico: null_count, distinct_count, sample_values (5), "
    "min_value, max_value por columna. El LLM propone comment, data_quality_note y semantic_hint. "
    "Resultado en semantic/technical_profile.json. Tiene fallback sin API."
)

doc.add_heading("Paso 2 — Generar grafo técnico", 2)
doc.add_paragraph(
    "Lee information_schema de DuckDB y genera semantic/technical_graph.ttl con nodos "
    "ex:Table y ex:Column. Describe estructura física, no significado de negocio. "
    "Se ingiere en Oxigraph triple a triple con IngestReport (ingested/skipped/rationale)."
)

doc.add_heading("Paso 3 — Leer Word y generar business graph puro", 2)
doc.add_paragraph("Cuatro etapas:")

doc.add_paragraph("3.1 — Parseo en secciones por Heading 1/2/3", style="List Number")
doc.add_paragraph(
    "El Word se divide en secciones. Cada sección tiene title (H1), subtitle (H2/3) "
    "y lista de párrafos. Sin headings → una sola sección."
)
doc.add_paragraph("3.2 — Chunking con solapamiento", style="List Number")
doc.add_paragraph(
    "Chunks de hasta 5.000 caracteres con 500 de solapamiento. Cada chunk hereda "
    "title y subtitle de su sección."
)
doc.add_paragraph("3.3 — Extracción con LLM: UNA ENTRADA POR TÉRMINO", style="List Number")
doc.add_paragraph(
    "CAMBIO CLAVE respecto a versiones anteriores: el prompt pide una entrada por término "
    "del documento, no una entrada por sustantivo canónico. Si el glosario define "
    "'cliente residencial' y 'cliente activo' en secciones separadas, el LLM devuelve "
    "DOS entradas, cada una con su propia definición preservada del documento."
)
for bp in [
    "term_id en PascalCase del term_label (ej: ClienteActivo, ClienteResidencial).",
    "standard_label: sustantivo canónico compartido (ej: 'cliente' para ambos).",
    "synonyms: otras formas de mencionar ESE MISMO término calificado.",
    "is_standard_candidate=true solo si el término ES el sustantivo puro.",
    "Definición exacta del documento preservada por término.",
    "Los nombres de tablas del DWH se envían como ancla para identificar el canónico.",
    "NO producir SQL, tablas, columnas ni mappings técnicos.",
]:
    doc.add_paragraph(bp, style="List Bullet")

doc.add_paragraph("3.4 — Fusión y deduplicación por term_label", style="List Number")
doc.add_paragraph(
    "Los resultados de todos los chunks se fusionan por term_label normalizado (minúsculas). "
    "Múltiples términos con el mismo standard_label coexisten — eso es correcto. "
    "Si el mismo term_label aparece en más de un chunk, gana la definición más larga "
    "y los sinónimos se acumulan."
)

doc.add_paragraph("Resultado en business_terms_review.json — estructura por término:")
add_code(doc,
"""{
  "term_id":       "ClienteActivo",       // PascalCase del term_label
  "term_label":    "cliente activo",       // como aparece en el documento
  "definition":    "Aquel que mantiene una relación comercial vigente...",
  "is_standard":   false,                  // editable por el usuario
  "standard_label":"cliente",              // sustantivo canónico compartido
  "synonyms":      ["cliente vigente", "cliente habilitado"],
  "rationale":     "Variante calificada de cliente...",
  "review_status": "candidate"
}""")

doc.add_paragraph("Métricas del documento mostradas en la UI:")
add_table(doc,
    ["Métrica", "Descripción"],
    [
        ["Títulos (H1)", "Secciones de primer nivel"],
        ["Secciones", "Total de secciones parseadas"],
        ["Chunks al LLM", "Fragmentos enviados al modelo"],
        ["Términos extraídos", "Términos únicos después de fusión"],
        ["Conceptos estándar", "Ítems con is_standard = true"],
        ["Sinónimos", "Total de variantes registradas"],
    ],
    col_widths=[2.0, 4.2]
)
doc.add_paragraph(
    "Las métricas se persisten en session_state y sobreviven reruns. "
    "En recarga de página se recalculan desde el JSON guardado."
)

doc.add_heading("review_items_to_business_turtle() — lógica de la definición del StandardBusinessConcept", 2)
doc.add_paragraph(
    "El nodo ex:StandardBusinessConcept se crea una vez por standard_label único. "
    "Su businessDefinition se toma del ítem marcado is_standard=true. "
    "Si ninguno está marcado, se usa la definición más larga entre los ítems que apuntan a ese standard_label. "
    "Los BusinessTerm conservan cada uno su propia definición individual."
)

doc.add_heading("Paso 4 — Revisar conceptos estándar (humano en el loop)", 2)
doc.add_paragraph(
    "data_editor con campos editables: is_standard, standard_label, synonyms, definition, review_status. "
    "Al guardar, se regenera business_graph.ttl y se reingiere en Oxigraph."
)
doc.add_paragraph("El grafo de negocio contiene:")
for bp in [
    "ex:StandardBusinessConcept por cada standard_label único.",
    "ex:BusinessTerm por cada término del documento, con su propia definición.",
    "ex:synonymOf conectando cada variante con su concepto canónico.",
    "NO contiene mappings técnicos, tablas, columnas ni reglas SQL.",
]:
    doc.add_paragraph(bp, style="List Bullet")

doc.add_heading("get_approved_standard_concepts() — consolidación para el mapping builder", 2)
doc.add_paragraph(
    "Agrupa por standard_label y concatena las definiciones de todos los términos "
    "que apuntan al mismo canónico, separadas por ' / '. Esto garantiza que el LLM "
    "de mapping reciba TODAS las condiciones de negocio para derivar la sql_rule completa. "
    "Ejemplo: definición de 'cliente residencial' + ' / ' + definición de 'cliente activo' "
    "→ el LLM puede derivar customer_type = 'RESIDENTIAL' AND status = 'ACTIVE'."
)

doc.add_heading("Paso 5 — Generar hipótesis de mappings técnicos", 2)
doc.add_paragraph("El LLM recibe:")
doc.add_paragraph("1. Conceptos estándar con definiciones consolidadas.", style="List Number")
doc.add_paragraph("2. Metadata técnica con sample_values serializado con json.dumps (booleanos como false/true).", style="List Number")
doc.add_paragraph("El prompt instruye explícitamente a:")
for bp in [
    "Traducir condiciones de estado a SQL: 'permanecen impagas' → status = 'UNPAID'.",
    "Traducir condiciones temporales a SQL: 'fecha superada' → due_date < CURRENT_DATE.",
    "Traducir exclusiones: 'no se consideran las con plan de pago' → payment_plan_flag = false.",
    "Combinar múltiples condiciones con AND en una sola sql_rule.",
    "Usar el case exacto de los valores de la metadata (false/true en minúsculas, 'UNPAID' en mayúsculas).",
]:
    doc.add_paragraph(bp, style="List Bullet")

doc.add_heading("Paso 6 — Revisar y aprobar mappings (humano en el loop)", 2)
doc.add_paragraph(
    "data_editor con campos: table, columns, value, sql_rule, mapping_status. "
    "Solo los mappings con mapping_status = 'approved' pasan al grafo publicado."
)

doc.add_heading("Paso 7 — Publicar grafo semántico (con resolución de conflictos)", 2)
doc.add_paragraph("Dividido en tres sub-pasos:")

doc.add_heading("Sub-paso 7a — Preparar draft", 3)
doc.add_paragraph(
    "prepare_publish_draft(): arma el Turtle del nuevo grafo y detecta conflictos "
    "comparando ex:sqlRule del nuevo grafo vs el store. NO toca el store."
)

doc.add_heading("Sub-paso 7b — Resolver conflictos", 3)
doc.add_paragraph(
    "Si algún concepto tiene ex:sqlRule distinta en el store y en el nuevo grafo, "
    "el LLM clasifica cada conflicto:"
)
add_table(doc,
    ["Clasificación", "Significado", "Propuesta LLM", "Pre-selección UI"],
    [
        ["🟡 complement", "La nueva extiende la existente", "Regla fusionada con AND", "Usar regla fusionada"],
        ["🔴 conflict", "Se contradicen", "Regla más restrictiva", "Sin pre-selección (bloqueante)"],
        ["🟢 redundant", "Nueva es subconjunto", "Mantener existente", "Usar regla nueva"],
    ],
    col_widths=[1.4, 2.0, 1.8, 1.8]
)
doc.add_paragraph(
    "El botón de publicación queda deshabilitado hasta que todos los conflictos estén resueltos. "
    "Resoluciones persistidas en semantic/sql_rule_conflicts.json."
)
add_code(doc,
"""{
  "conflict_id":   "Deuda_sqlRule",
  "concept_uri":   "http://example.com/semantic-layer#Deuda",
  "rule_existing": "status = 'UNPAID' AND payment_plan_flag = false",
  "rule_new":      "status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = false",
  "llm_decision":  "complement",
  "llm_merged":    "status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = false",
  "user_decision": "use_merged",
  "resolved":      true
}""")

doc.add_heading("Sub-paso 7c — Publicar al store", 3)
doc.add_paragraph(
    "publish_with_resolutions(): aplica decisiones al Turtle, llama "
    "gs.remove_predicate('ex:sqlRule') para borrar las reglas viejas del store "
    "(evita el skip del ingest por triple existente), e ingiere el Turtle final. "
    "La regla SQL se escribe directamente en el nodo StandardBusinessConcept para "
    "que semantic_graph.py la recupere por SPARQL sin navegar el TechnicalMapping."
)

doc.add_heading("Paso 8 — Ejecutar pregunta Text-to-SQL (grafo cerrado)", 2)
doc.add_paragraph(
    "El agente opera con el principio de grafo cerrado: si la pregunta menciona un "
    "concepto que no está en el grafo publicado, NO genera SQL — bloquea y pide "
    "que se defina el término primero."
)
add_table(doc,
    ["semantic_status", "Significado", "Comportamiento"],
    [
        ["ok", "Conceptos encontrados con reglas SQL aprobadas", "Genera SQL con todas las reglas SQL obligatorias combinadas con AND"],
        ["no_rules", "Conceptos encontrados pero mappings no aprobados", "Bloquea. Muestra qué conceptos encontró y pide aprobar mappings (paso 6) y republicar (paso 7)"],
        ["not_found", "Ningún concepto de la pregunta está en el grafo", "Bloquea. Muestra instrucciones para agregar el término al Word y recorrer el flujo"],
        ["baseline", "Modo sin grafo semántico", "Genera SQL solo con metadata técnica (sin reglas de negocio)"],
    ],
    col_widths=[1.2, 2.2, 2.8]
)
doc.add_paragraph("Contexto semántico enviado al LLM cuando semantic_status = 'ok':")
add_code(doc,
"""Concepto estándar: deuda
Términos asociados: deuda, morosidad, deuda vencida, saldo impago vencido
Definición: Obligaciones de pago que permanecen impagas y cuya fecha de vencimiento ya fue superada...
Regla SQL obligatoria: status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = false

Concepto estándar: cliente
Términos asociados: cliente, cliente residencial, cliente activo, cliente hogar
Definición: ...
Regla SQL obligatoria: customer_type = 'RESIDENTIAL' AND status = 'ACTIVE'""")

doc.add_heading("Render del subgrafo de trazabilidad", 2)
doc.add_paragraph(
    "El subgrafo Mermaid se renderiza via la API pública mermaid.ink. "
    "Streamlit stripea los <script> del HTML por seguridad, por lo que el enfoque CDN "
    "no funciona. El flujo es:"
)
for bp in [
    "Generar el string Mermaid con flowchart LR (conceptos → términos → reglas SQL).",
    "Sanitizar con _mermaid_safe(): '\"' → \"'\", '<' → 'menor que', '>' → 'mayor que'.",
    "Encodear en base64 URL-safe.",
    "GET https://mermaid.ink/svg/{encoded} → recibe SVG.",
    "Embeber el SVG en un <div> y renderizar con components.html().",
    "Fallback: si la API falla, mostrar el código fuente con st.code().",
]:
    doc.add_paragraph(bp, style="List Bullet")

# ══════════════════════════════════════════════════════════════════════════════
# 4. MÓDULOS PYTHON
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("4. Módulos Python — descripción detallada", 1)

modules = [
    ("app.py", [
        "Interfaz Streamlit. Centraliza el flujo gobernado completo.",
        "render_mermaid(): usa mermaid.ink API → SVG embebido en components.html(). El enfoque CDN no funciona en Streamlit porque los <script> son stripeados.",
        "Sidebar: Reset semántico (borra grafos/JSONs/store/conflicts/doc_stats) y Reset completo (también DuckDB).",
        "Sección 5 dividida en 5a (prepare_publish_draft), 5b (resolver conflictos), 5c (publish_with_resolutions).",
        "Sección 7: gestión de semantic_status con tres casos de bloqueo más flujo normal.",
        "Métricas del Word en session_state, con recálculo desde JSON en recarga de página.",
    ]),
    ("src/db_interface.py", [
        "ABC DatabaseAdapter: reset(), load_csv(), load_all_csvs(), get_schema_metadata(), run_sql().",
    ]),
    ("src/database.py", [
        "Factory + singleton. ACTIVE_ADAPTER = 'duckdb'. get_db(), reset_db_instance().",
    ]),
    ("src/adapters/duckdb_adapter.py", [
        "import duckdb solo aquí. CREATE TABLE sin OR REPLACE para carga incremental idempotente.",
    ]),
    ("src/db.py", [
        "Thin wrapper de compatibilidad. Delega a get_db().",
    ]),
    ("src/graph_interface.py", [
        "ABC GraphStoreAdapter: reset(), ingest_turtle()→IngestReport, node_exists(), query_sparql(), export_turtle(), remove_predicate(uri)→int.",
        "remove_predicate: borra todos los triples con ese predicado. Clave para upsert de ex:sqlRule.",
    ]),
    ("src/graph_store.py", [
        "Factory + singleton. ACTIVE_GRAPH_STORE = 'oxigraph'. Fallback automático a 'rdflib'.",
    ]),
    ("src/adapters/oxigraph_adapter.py", [
        "Store persistente en semantic/oxigraph_store/. import pyoxigraph solo aquí.",
        "_open_store() con recuperación automática de corrupción.",
        "reset(): self._store = None + gc.collect() antes de rmtree para liberar lock.",
        "remove_predicate(): quads_for_pattern(None, predicate, None, None) + store.remove().",
    ]),
    ("src/adapters/rdflib_adapter.py", [
        "Fallback in-memory. No persiste en disco. Implementa remove_predicate() con graph.triples((None, p, None)).",
    ]),
    ("src/metadata_profiler.py", [
        "Profiling técnico: null_count, distinct_count, sample_values, min/max por columna.",
        "LLM propone comment, data_quality_note, semantic_hint. Fallback sin API.",
        "Produce metadata técnica inferida, NO definiciones de negocio.",
    ]),
    ("src/technical_graph_builder.py", [
        "Genera technical_graph.ttl con ex:Table y ex:Column. Retorna (turtle, ingest_report).",
    ]),
    ("src/rdf_builder.py", [
        "parse_docx_sections(): secciones por Heading 1/2/3.",
        "chunk_section(): 5000 chars con 500 de solapamiento.",
        "extract_business_terms_from_document(): UNA ENTRADA POR TÉRMINO. term_id en PascalCase del term_label.",
        "merge_extracted_terms(): deduplicación por term_label (no por standard_label). Múltiples términos con el mismo standard_label coexisten.",
        "review_items_to_business_turtle(): StandardBusinessConcept con definición del ítem is_standard=true; BusinessTerm con definición individual.",
        "get_approved_standard_concepts(): agrupa por standard_label y concatena definiciones con ' / ' para que el mapping builder vea todas las condiciones.",
        "build_business_graph_from_docx(): retorna (review_items, turtle, doc_stats, ingest_report).",
        "build_business_graph_from_review(): retorna (items, turtle, ingest_report).",
    ]),
    ("src/mapping_hypothesis_builder.py", [
        "generate_mapping_hypotheses(): prompt con instrucciones explícitas para traducir condiciones de la definición a SQL (estado, temporales, exclusiones, AND combinado).",
        "format_schema_for_mapping(): json.dumps para sample_values → booleanos como false/true.",
        "mapping_to_turtle(): escribe ex:sqlRule en el nodo TechnicalMapping Y directamente en el StandardBusinessConcept.",
        "prepare_publish_draft(): arma Turtle y detecta conflictos. No toca el store.",
        "publish_with_resolutions(draft, conflicts): aplica resoluciones + remove_predicate(ex:sqlRule) + ingest.",
        "publish_approved_semantic_graph(): atajo directo para store en cero.",
    ]),
    ("src/rule_conflict_resolver.py", [
        "detect_conflicts(turtle): extrae ex:sqlRule del nuevo grafo (solo StandardBusinessConcept), compara contra el store. Para cada diferencia llama al LLM para clasificar (complement/conflict/redundant) y proponer regla merged.",
        "apply_resolutions(conflicts, turtle): reemplaza reglas en el Turtle según decisión del usuario (accept_new / keep_existing / use_merged / edit).",
        "Persiste en semantic/sql_rule_conflicts.json.",
    ]),
    ("src/semantic_graph.py", [
        "Consulta Oxigraph via SPARQL. No carga .ttl en RAM.",
        "get_standard_concepts_with_terms(): deduplicación por URI (el store puede tener el mismo concepto desde múltiples .ttl). Términos deduplicados por label normalizado. sql_rules con DISTINCT.",
        "get_semantic_context(): matching pregunta → términos → conceptos → reglas.",
        "build_mermaid_subgraph(): deduplicación por concept_id antes de renderizar. _mermaid_safe() sanitiza < > \" para evitar que Mermaid rompa silenciosamente.",
        "bootstrap_graph_store_if_empty(): al arrancar, si el store está vacío pero los .ttl existen, los ingiere.",
        "Matching: determinístico — normalización NFD + minúsculas + match frase/prefijo. Sin embeddings.",
    ]),
    ("src/agent.py", [
        "format_schema(): json.dumps para sample_values/min/max → booleanos como false/true.",
        "generate_semantic_sql(): retorna (sql, context, mermaid, selected_concepts, semantic_status).",
        "semantic_status: 'ok' | 'no_rules' | 'not_found' | 'baseline'.",
        "execute_question(): bloquea sin generar SQL si semantic_status != 'ok'. Retorna blocked_reason con instrucciones accionables.",
    ]),
    ("src/prompts.py", [
        "BASELINE_SQL_PROMPT: regla de respetar case exacto de sample_values (false/true en minúsculas).",
        "SEMANTIC_SQL_PROMPT: combinar todas las Reglas SQL obligatorias con AND, no cambiar case, booleanos en minúsculas.",
    ]),
]

for mod_name, bullets in modules:
    doc.add_heading(mod_name, 2)
    for b in bullets:
        doc.add_paragraph(b, style="List Bullet")

# ══════════════════════════════════════════════════════════════════════════════
# 5. ONTOLOGÍA RDF
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("5. Ontología RDF", 1)
add_code(doc,
"""@prefix ex:   <http://example.com/semantic-layer#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

# Clases
ex:StandardBusinessConcept  a rdfs:Class .  # concepto canónico de negocio
ex:BusinessTerm             a rdfs:Class .  # término / sinónimo con definición propia
ex:Table                    a rdfs:Class .  # tabla física del DWH
ex:Column                   a rdfs:Class .  # columna física del DWH
ex:TechnicalMapping         a rdfs:Class .  # mapping técnico aprobado

# Propiedades
ex:businessDefinition  # definición del término o concepto
ex:sqlRule             # regla SQL WHERE — en TechnicalMapping Y en StandardBusinessConcept
ex:mapsToTable         # TechnicalMapping → Table
ex:mapsToColumn        # TechnicalMapping → Column
ex:synonymOf           # BusinessTerm → StandardBusinessConcept
ex:isStandard          # literal "true"/"false"
ex:standardLabel       # label del canónico asociado
ex:reviewStatus        # candidate / approved / rejected
ex:mappingStatus       # candidate / approved / rejected
ex:confidence          # high / medium / low
ex:mapsConcept         # TechnicalMapping → StandardBusinessConcept
ex:inferenceRationale
ex:mapsToValue""")

# ══════════════════════════════════════════════════════════════════════════════
# 6. ARCHIVOS GENERADOS
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("6. Archivos generados por la demo", 1)
add_table(doc,
    ["Archivo", "Generado por", "Editado por", "Descripción"],
    [
        ["data/demo.duckdb", "Paso 1", "—", "Base de datos DuckDB con los CSV cargados"],
        ["semantic/technical_profile.json", "Paso 1", "—", "Profiling técnico enriquecido con LLM"],
        ["semantic/technical_graph.ttl", "Paso 2", "—", "Grafo RDF de tablas y columnas del DWH"],
        ["semantic/business_graph.ttl", "Paso 3 / Paso 4", "—", "Grafo de negocio puro (un BusinessTerm por término del Word)"],
        ["semantic/business_terms_review.json", "Paso 3", "Usuario (Paso 4)", "Términos y estándares propuestos / revisados"],
        ["semantic/mapping_hypotheses.json", "Paso 5", "Usuario (Paso 6)", "Mappings técnicos candidatos / aprobados"],
        ["semantic/sql_rule_conflicts.json", "Paso 7a", "Usuario (Paso 7b)", "Conflictos de reglas SQL y resoluciones del usuario"],
        ["semantic/published_semantic_graph.ttl", "Paso 7c", "—", "Grafo final usado por el agente"],
        ["semantic/oxigraph_store/", "Pasos 2,3,4,7", "—", "Store persistente Oxigraph en disco"],
    ],
    col_widths=[2.5, 1.2, 1.4, 2.1]
)

# ══════════════════════════════════════════════════════════════════════════════
# 7. DECISIONES DE DISEÑO
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("7. Decisiones de diseño", 1)

decisions = [
    ("Una entrada por term_label (no por standard_label)",
     "El grafo es una red de relaciones, no un diccionario. 'cliente activo' y 'cliente residencial' "
     "son BusinessTerm distintos, cada uno con su propia definición y apuntando al mismo "
     "StandardBusinessConcept 'cliente' via synonymOf. El prompt de extracción pide "
     "explícitamente una entrada por término definido en el documento. "
     "La fusión desuplica por term_label, no por standard_label."),
    ("Definiciones consolidadas para el mapping builder",
     "get_approved_standard_concepts() concatena las definiciones de todos los BusinessTerm "
     "que apuntan al mismo standard_label, separadas por ' / '. El LLM de mapping recibe "
     "todas las condiciones y puede derivar una sql_rule que combine customer_type = 'RESIDENTIAL' "
     "AND status = 'ACTIVE' a partir de dos definiciones distintas."),
    ("Grafo cerrado en el agente",
     "Si la pregunta menciona un concepto no publicado, el agente bloquea sin generar SQL. "
     "semantic_status: 'not_found' → error + instrucciones. "
     "'no_rules' → warning + pide aprobar mappings. Solo 'ok' genera SQL."),
    ("Upsert de ex:sqlRule por remove_predicate",
     "Antes de publicar se borran todos los ex:sqlRule del store con remove_predicate(). "
     "Sin esto, ingest_turtle() skipea los triples existentes y el agente sigue usando "
     "la regla SQL de la publicación anterior."),
    ("Resolución incremental de conflictos de reglas SQL",
     "Al publicar sobre un store no vacío, se comparan las ex:sqlRule del nuevo grafo vs el store. "
     "El LLM clasifica cada diferencia como complement/conflict/redundant y propone una regla merged. "
     "El usuario decide. La publicación es bloqueante hasta resolver todos los conflictos."),
    ("Serialización correcta de booleanos",
     "Python convierte bool a 'True'/'False' en f-strings. Todos los puntos donde metadata "
     "técnica se pasa al LLM usan json.dumps() → 'false'/'true' en minúsculas, "
     "que es el case exacto de los valores en DuckDB."),
    ("Deduplicación en el store",
     "El mismo concepto puede estar ingerido desde múltiples .ttl (business_graph + published). "
     "get_standard_concepts_with_terms() deduplica por URI. Los sinónimos se deduplichan por "
     "label normalizado. Las sql_rules usan SELECT DISTINCT."),
    ("Render de subgrafo vía mermaid.ink",
     "Streamlit stripea los <script> del HTML, por lo que el enfoque CDN no funciona. "
     "render_mermaid() llama a mermaid.ink API, recibe SVG, y lo embebe en components.html(). "
     "_mermaid_safe() sanitiza '<' y '>' que rompen el parser de Mermaid silenciosamente."),
    ("Bootstrap automático del store",
     "Al arrancar la app, bootstrap_graph_store_if_empty() ingiere los .ttl existentes "
     "si el store está vacío. Garantiza que una recarga de página no pierde el trabajo previo."),
    ("Carga incremental de CSVs idempotente",
     "CREATE TABLE sin OR REPLACE. Si la tabla ya existe se avisa sin sobreescribir. "
     "Se puede cargar en batches adicionales sin perder datos existentes."),
    ("Separación total negocio/técnico",
     "El LLM extrae términos de negocio en el paso 3 (sin tocar tablas/columnas), "
     "y propone mappings en el paso 5. Nunca mezcla responsabilidades. "
     "Cada paso es revisable y descartable de forma independiente."),
    ("Matching determinístico sin embeddings",
     "Normalización NFD + minúsculas + match por frase o palabras con prefijo. "
     "El LLM extrae sinónimos al procesar el Word — esos sinónimos son suficientes. "
     "Sistema 100% reproducible sin dependencias de modelos de embedding."),
]

for title, body in decisions:
    doc.add_heading(title, 2)
    doc.add_paragraph(body)

# ══════════════════════════════════════════════════════════════════════════════
# 8. DATOS DE PRUEBA
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("8. Datos de prueba", 1)

doc.add_heading("customers.csv", 2)
add_code(doc,
"""customer_id,customer_name,customer_type,status
1,Juan Perez,RESIDENTIAL,ACTIVE
2,Empresa Norte,COMMERCIAL,ACTIVE
3,Ana Gomez,RESIDENTIAL,ACTIVE
4,Cliente Inactivo,RESIDENTIAL,INACTIVE""")

doc.add_heading("invoices.csv", 2)
add_code(doc,
"""invoice_id,customer_id,amount,status,due_date,payment_plan_flag
101,1,10000,UNPAID,2026-05-10,false
102,1,5000,PAID,2026-05-20,false
103,2,20000,UNPAID,2026-05-05,false
104,3,7000,UNPAID,2026-07-10,false
105,3,3000,UNPAID,2026-04-01,true
106,4,9000,UNPAID,2026-04-15,false""")

doc.add_heading("Análisis fila a fila", 2)
add_table(doc,
    ["id", "cust_type", "status_c", "status_f", "due_date", "plan_flag", "Incluido", "Razón exclusión"],
    [
        ["101", "RESIDENTIAL", "ACTIVE", "UNPAID", "2026-05-10", "false", "✅", "—"],
        ["102", "RESIDENTIAL", "ACTIVE", "PAID",   "2026-05-20", "false", "❌", "status_factura = PAID"],
        ["103", "COMMERCIAL",  "ACTIVE", "UNPAID", "2026-05-05", "false", "❌", "customer_type = COMMERCIAL"],
        ["104", "RESIDENTIAL", "ACTIVE", "UNPAID", "2026-07-10", "false", "❌", "due_date > CURRENT_DATE"],
        ["105", "RESIDENTIAL", "ACTIVE", "UNPAID", "2026-04-01", "true",  "❌", "payment_plan_flag = true"],
        ["106", "RESIDENTIAL", "INACTIVE","UNPAID","2026-04-15", "false", "❌", "status_cliente = INACTIVE"],
    ],
    col_widths=[0.5, 1.1, 1.0, 0.9, 1.0, 0.9, 0.7, 1.6]
)
doc.add_paragraph("Resultado: SUM(amount) = 10.000 (solo invoice_id=101).")

# ══════════════════════════════════════════════════════════════════════════════
# 9. CÓMO EJECUTAR
# ══════════════════════════════════════════════════════════════════════════════
doc.add_heading("9. Cómo ejecutar", 1)

doc.add_heading("Prerrequisitos", 2)
for b in [
    "Python 3.10+ (desarrollado con Python 3.12)",
    ".venv en la raíz del proyecto",
    ".env con OPENAI_API_KEY=sk-...",
    "VS Code abierto sobre la carpeta raíz (no sobre src/)",
    "src/__init__.py presente",
    "Conexión a internet para render de subgrafos (mermaid.ink)",
]:
    doc.add_paragraph(b, style="List Bullet")

doc.add_heading("Comando", 2)
add_code(doc, "source .venv/bin/activate && streamlit run app.py")

doc.add_heading("Secuencia en la UI", 2)
for i, s in enumerate([
    "Subir CSVs con el file uploader (se cargan automáticamente en DuckDB).",
    "Click 'Generar grafo técnico'.",
    "Click 'Leer Word y generar business graph' (subir .docx o usar el default). Ver métricas.",
    "Revisar conceptos estándar en el data_editor → 'Guardar revisión de estándares'.",
    "Click 'Generar hipótesis de mappings'.",
    "Revisar mappings → cambiar mapping_status a 'approved' → 'Guardar mappings editados'.",
    "Click 'Preparar publicación (detectar conflictos)'. Si hay conflictos, resolverlos y guardar resoluciones.",
    "Click 'Publicar grafo semántico al store'.",
    "Ejecutar la pregunta con modo semántico. Si aparece 'no_rules' o 'not_found', seguir las instrucciones.",
    "Comparar con modo baseline (desactivar el checkbox).",
], 1):
    doc.add_paragraph(f"{i}. {s}")

# ── Footer ────────────────────────────────────────────────────────────────────
doc.add_page_break()
fp = doc.add_paragraph("Generado con IBM Bob — Demo Capa Semántica v3")
fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
fp.runs[0].font.size = Pt(8)
fp.runs[0].font.color.rgb = RGBColor(0x57, 0x60, 0x6A)

doc.save("documentacion_demo_capa_semantica_actualizada.docx")
print("OK: documentacion_demo_capa_semantica_actualizada.docx generado.")
