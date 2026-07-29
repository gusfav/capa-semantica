"""
app.py

Interfaz Streamlit de la demo de capa semantica.

Objetivo:
- Mostrar en la web que tareas va ejecutando la app.
- Permitir reiniciar la demo desde cero.
- Separar metadata tecnica, grafo de negocio, revision de conceptos estandar,
  mappings tecnicos candidatos y grafo semantico publicado.

Flujo gobernado:
1. Inicializar DuckDB y capturar metadata tecnica.
2. Generar grafo tecnico.
3. Leer Word y generar grafo SOLO de negocio.
4. Revisar que terminos son conceptos estandar.
5. Proponer mappings tecnicos solo para conceptos estandar.
6. Revisar/aprobar mappings.
7. Publicar grafo semantico final.
8. Ejecutar pregunta Text-to-SQL usando el grafo publicado.
"""

from pathlib import Path

import pandas as pd
import streamlit as st
from src.db import initialize_database, get_schema_metadata, reset_database, load_csv_into_duckdb
from src.technical_graph_builder import build_technical_graph_from_dwh
from src.rdf_builder import (
    build_business_graph_from_docx,
    build_business_graph_from_review,
    load_standard_review,
    save_standard_review,
)
from src.mapping_hypothesis_builder import (
    generate_mapping_hypotheses,
    load_mapping_hypotheses,
    save_mapping_hypotheses,
    prepare_publish_draft,
    publish_with_resolutions,
    publish_approved_semantic_graph,
)
from src.rule_conflict_resolver import (
    load_conflicts,
    save_conflicts,
    all_resolved,
)
from src.semantic_graph import bootstrap_graph_store_if_empty
from src.agent import execute_question

# Bootstrap: si el store de grafos esta vacio pero los .ttl existen, los ingiere.
bootstrap_graph_store_if_empty()

# Contador de resets — se usa como key dinamica del file uploader
# para forzar que Streamlit lo trate como un widget nuevo despues de un reset.
if "csv_uploader_version" not in st.session_state:
    st.session_state["csv_uploader_version"] = 0


# -------------------------------------------------------------------
# Helpers generales
# -------------------------------------------------------------------

def file_exists(path: str) -> bool:
    """
    Valida si existe un archivo en el proyecto.
    """
    return Path(path).exists()


def delete_if_exists(path: str):
    """
    Borra un archivo si existe.

    No falla si el archivo no existe.
    """
    file_path = Path(path)

    if file_path.exists():
        file_path.unlink()


def reset_semantic_assets():
    """
    Borra artefactos semanticos generados por la demo.

    No borra:
    - CSVs
    - Word de negocio
    - ontology.ttl
    - codigo fuente
    """
    generated_files = [
        "semantic/technical_profile.json",
        "semantic/technical_graph.ttl",
        "semantic/business_graph.ttl",
        "semantic/business_terms_review.json",
        "semantic/mapping_hypotheses.json",
        "semantic/published_semantic_graph.ttl",
        "semantic/sql_rule_conflicts.json",
    ]

    for file in generated_files:
        delete_if_exists(file)

    # Limpiar el graph store (Oxigraph) para que los triples
    # no persistan de sesiones anteriores.
    from src.graph_store import get_graph_store, reset_graph_store_instance
    get_graph_store().reset()
    reset_graph_store_instance()

    # Limpiar metricas del documento de la sesion
    st.session_state.pop("doc_stats", None)


def reset_full_demo():
    """
    Borra todos los artefactos generados.

    Deja la demo como al inicio:
    - CSVs quedan
    - Word queda
    - ontology.ttl queda
    - DuckDB se borra (tablas eliminadas)
    - grafos, JSONs y graph store se borran

    Tambien resetea los singletons de database y graph store para
    que la proxima operacion abra conexiones limpias.
    """
    reset_semantic_assets()

    # Resetear el adapter de DB: borra el archivo .duckdb y su WAL,
    # luego descarta el singleton para que se recree en la proxima llamada.
    from src.database import get_db, reset_db_instance
    get_db().reset()
    reset_db_instance()


def render_mermaid(mermaid_code: str):
    """
    Renderiza un diagrama Mermaid dentro de Streamlit via mermaid.ink.

    Obtiene el SVG desde la API publica y lo embebe directamente en un
    bloque HTML — st.image no soporta SVG, pero st.html si.

    Si la llamada falla (sin conexion, timeout) muestra el codigo fuente
    como fallback.
    """
    import base64
    import requests
    import streamlit.components.v1 as components

    graph_bytes = mermaid_code.encode("utf-8")
    encoded     = base64.urlsafe_b64encode(graph_bytes).decode("utf-8")
    url         = f"https://mermaid.ink/svg/{encoded}"

    try:
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            svg = response.text
            # Embeber el SVG en un div con scroll horizontal por si es ancho
            html = f"""
            <div style="overflow-x: auto; padding: 8px;">
              {svg}
            </div>
            """
            components.html(html, height=420, scrolling=True)
        else:
            st.code(mermaid_code, language="text")
    except Exception:
        st.code(mermaid_code, language="text")


def normalize_list_field(value):
    """
    Convierte un campo editable de Streamlit a lista.

    En data_editor es mas comodo editar listas como texto:
    "status, due_date, amount"

    Esta funcion lo convierte a:
    ["status", "due_date", "amount"]
    """
    if isinstance(value, list):
        return value

    if value is None:
        return []

    try:
        if pd.isna(value):
            return []
    except Exception:
        pass

    value = str(value).strip()

    if not value:
        return []

    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def clean_records(df: pd.DataFrame) -> list[dict]:
    """
    Convierte un DataFrame editado en Streamlit a lista de diccionarios,
    reemplazando NaN por strings vacios.

    Esto evita problemas al guardar JSON.
    """
    clean_df = df.copy()
    clean_df = clean_df.fillna("")

    return clean_df.to_dict(orient="records")


def show_task_header(title: str, description: str):
    """
    Muestra un bloque visual de explicacion antes de ejecutar una tarea.
    """
    st.subheader(title)
    st.caption(description)


# -------------------------------------------------------------------
# Configuracion general de la pagina
# -------------------------------------------------------------------

st.set_page_config(
    page_title="Semantic Layer Demo",
    layout="wide"
)

st.title("Semantic Layer Demo")

st.write(
    "Demo local: Text-to-SQL con metadata tecnica, grafo de negocio, "
    "conceptos estandar, mappings aprobados y trazabilidad del proceso."
)


# -------------------------------------------------------------------
# Sidebar: control de demo
# -------------------------------------------------------------------

st.sidebar.header("Control de demo")

st.sidebar.write(
    "Usa estos botones para limpiar artefactos generados y volver a ejecutar "
    "la demo desde cero."
)

if st.sidebar.button("Reset semantico", use_container_width=True):
    reset_semantic_assets()
    st.sidebar.success("Artefactos semanticos borrados.")
    st.rerun()

if st.sidebar.button("Reset completo", use_container_width=True):
    reset_full_demo()
    # Incrementar la version del uploader fuerza a Streamlit a tratarlo
    # como un widget nuevo: no recuerda los archivos anteriores.
    st.session_state["csv_uploader_version"] += 1
    st.sidebar.success("Demo reiniciada desde cero.")
    st.rerun()

st.sidebar.divider()

st.sidebar.caption(
    "Reset semantico borra grafos y JSONs generados. "
    "Reset completo tambien borra DuckDB."
)


st.divider()


# -------------------------------------------------------------------
# Estado general de archivos
# -------------------------------------------------------------------

with st.expander("Estado general de assets", expanded=True):
    status_rows = []

    # CSVs disponibles en data/ (dinamico)
    csv_files_found = sorted(Path("data").glob("*.csv")) if Path("data").exists() else []
    for csv_file in csv_files_found:
        status_rows.append({
            "asset": f"CSV {csv_file.stem}",
            "path": str(csv_file),
            "exists": True,
            "type": "input",
        })

    if not csv_files_found:
        status_rows.append({
            "asset": "CSV (ninguno)",
            "path": "data/",
            "exists": False,
            "type": "input",
        })

    status_rows += [
        {
            "asset": "Business Word",
            "path": "docs/business_glossary.docx",
            "exists": file_exists("docs/business_glossary.docx"),
            "type": "input",
        },
        {
            "asset": "Ontology",
            "path": "semantic/ontology.ttl",
            "exists": file_exists("semantic/ontology.ttl"),
            "type": "input",
        },
        {
            "asset": "DuckDB",
            "path": "data/demo.duckdb",
            "exists": file_exists("data/demo.duckdb"),
            "type": "generated",
        },
        {
            "asset": "Technical profile",
            "path": "semantic/technical_profile.json",
            "exists": file_exists("semantic/technical_profile.json"),
            "type": "generated",
        },
        {
            "asset": "Technical graph",
            "path": "semantic/technical_graph.ttl",
            "exists": file_exists("semantic/technical_graph.ttl"),
            "type": "generated",
        },
        {
            "asset": "Business graph",
            "path": "semantic/business_graph.ttl",
            "exists": file_exists("semantic/business_graph.ttl"),
            "type": "generated",
        },
        {
            "asset": "Business terms review",
            "path": "semantic/business_terms_review.json",
            "exists": file_exists("semantic/business_terms_review.json"),
            "type": "generated",
        },
        {
            "asset": "Mapping hypotheses",
            "path": "semantic/mapping_hypotheses.json",
            "exists": file_exists("semantic/mapping_hypotheses.json"),
            "type": "generated",
        },
        {
            "asset": "Published semantic graph",
            "path": "semantic/published_semantic_graph.ttl",
            "exists": file_exists("semantic/published_semantic_graph.ttl"),
            "type": "generated",
        },
    ]

    st.dataframe(
        pd.DataFrame(status_rows),
        use_container_width=True,
        hide_index=True
    )


st.divider()


# -------------------------------------------------------------------
# 1. Preparacion de assets
# -------------------------------------------------------------------

st.header("1. Preparar assets")

col1, col2, col3 = st.columns(3)


# -------------------------------------------------------------------
# 1.1 Inicializar DuckDB
# -------------------------------------------------------------------

with col1:
    show_task_header(
        "DuckDB + metadata tecnica",
        "Carga los CSV en DuckDB y captura metadata tecnica inicial."
    )

    # --- Cargar CSVs ---
    # Cada archivo se procesa UNA SOLA VEZ por version de uploader.
    # session_state guarda los nombres ya procesados para no reintentar
    # en cada rerun que dispara Streamlit (ej: al presionar otro boton).
    uploader_ver  = st.session_state["csv_uploader_version"]
    processed_key = f"csv_processed_{uploader_ver}"
    if processed_key not in st.session_state:
        st.session_state[processed_key] = set()

    uploaded_csvs = st.file_uploader(
        "Agregar CSV(s) a data/",
        type=["csv"],
        accept_multiple_files=True,
        help="Cada CSV se carga en DuckDB al instante. Si la tabla ya existe se avisa sin sobreescribir.",
        key=f"csv_uploader_{uploader_ver}",
    )

    if uploaded_csvs:
        Path("data").mkdir(exist_ok=True)
        for uploaded_csv in uploaded_csvs:
            # Si ya fue procesado en este ciclo de uploader, solo mostrar estado.
            if uploaded_csv.name in st.session_state[processed_key]:
                continue
            dest = Path("data") / uploaded_csv.name
            dest.write_bytes(uploaded_csv.getvalue())
            try:
                result = load_csv_into_duckdb(dest)
                if result["status"] == "loaded":
                    st.success(
                        f"✅ `{uploaded_csv.name}` → tabla **{result['table_name']}** "
                        f"cargada con {result['rows']:,} filas."
                    )
                else:
                    st.warning(
                        f"⚠️ `{uploaded_csv.name}` no se cargó: la tabla "
                        f"**{result['table_name']}** ya existe en DuckDB."
                    )
            except Exception as e:
                st.error(f"❌ Error cargando `{uploaded_csv.name}`: {e}")
            finally:
                st.session_state[processed_key].add(uploaded_csv.name)

    existing_csvs = sorted(Path("data").glob("*.csv")) if Path("data").exists() else []
    if existing_csvs:
        names = ", ".join(f"`{f.name}`" for f in existing_csvs)
        st.caption(f"CSVs en data/: {names}")
    else:
        st.caption("No hay CSVs en data/. Subi al menos uno.")

    st.divider()

    # --- Reset DuckDB ---
    if st.button("Reset DuckDB", use_container_width=True, type="secondary"):
        reset_database()
        st.warning("DuckDB borrado. Los CSVs en data/ no fueron tocados.")
        st.rerun()

    st.caption(
        "Estado: `data/demo.duckdb` existe."
        if file_exists("data/demo.duckdb")
        else "Estado: DuckDB todavia no inicializado."
    )


# -------------------------------------------------------------------
# 1.2 Generar grafo tecnico
# -------------------------------------------------------------------

with col2:
    show_task_header(
        "Grafo tecnico",
        "Genera `technical_graph.ttl` desde DuckDB y su metadata tecnica."
    )

    if st.button("Generar grafo tecnico", use_container_width=True):
        progress = st.progress(0)

        with st.status("Generando grafo tecnico...", expanded=True) as status:
            try:
                st.write("Tarea 1/5: Abriendo metadata tecnica desde DuckDB.")
                progress.progress(15)

                st.write("Tarea 2/5: Leyendo tablas y columnas del DWH local.")
                progress.progress(35)

                st.write("Tarea 3/5: Transformando metadata tecnica a RDF/Turtle.")
                progress.progress(55)

                technical_turtle, ingest_report = build_technical_graph_from_dwh()

                st.write("Tarea 4/5: Guardando `semantic/technical_graph.ttl` e ingiriend en graph store.")
                progress.progress(80)

                st.write("Tarea 5/5: Grafo tecnico listo.")
                progress.progress(100)

                status.update(
                    label="Grafo tecnico generado correctamente.",
                    state="complete",
                    expanded=False
                )

                st.success("Grafo tecnico generado correctamente.")

                with st.expander(
                    f"📊 Graph store — {ingest_report['ingested']} triples ingeridos, "
                    f"{ingest_report['skipped']} skipped"
                ):
                    st.dataframe(
                        pd.DataFrame(ingest_report["triples"]),
                        use_container_width=True,
                        hide_index=True,
                    )

                with st.expander("Ver RDF técnico (Turtle)"):
                    st.code(technical_turtle, language="turtle")

            except Exception as e:
                status.update(
                    label="Error generando grafo tecnico.",
                    state="error",
                    expanded=True
                )

                st.error(f"No pude generar el grafo tecnico. Error: {e}")

    st.caption(
        "Estado: `semantic/technical_graph.ttl` existe."
        if file_exists("semantic/technical_graph.ttl")
        else "Estado: grafo tecnico no generado."
    )


# -------------------------------------------------------------------
# 1.3 Leer Word y generar grafo de negocio puro
# -------------------------------------------------------------------

with col3:
    show_task_header(
        "Business graph puro",
        "Lee el Word de negocio y genera conceptos/sinonimos sin mappings tecnicos."
    )

    uploaded_docx = st.file_uploader(
        "Seleccionar documento Word (.docx)",
        type=["docx"],
        help="Si no subis un archivo se usa docs/business_glossary.docx por defecto."
    )

    if uploaded_docx is not None:
        saved_docx_path = Path("docs") / uploaded_docx.name
        Path("docs").mkdir(exist_ok=True)
        saved_docx_path.write_bytes(uploaded_docx.getvalue())
        st.caption(f"Archivo cargado: `{saved_docx_path}`")
    else:
        saved_docx_path = None
        st.caption(
            "Sin archivo subido: se usara `docs/business_glossary.docx` por defecto."
        )

    if st.button("Leer Word y generar business graph", use_container_width=True):
        progress = st.progress(0)

        with st.status("Generando grafo de negocio...", expanded=True) as status:
            try:
                st.write("Tarea 1/6: Validando existencia del documento Word.")
                progress.progress(10)

                st.write("Tarea 2/6: Leyendo documento Word de negocio.")
                progress.progress(25)

                st.write("Tarea 3/6: Extrayendo terminos de negocio con LLM.")
                progress.progress(45)

                st.write("Tarea 4/6: Proponiendo conceptos estandar y sinonimos.")
                progress.progress(60)

                review_items, business_turtle, doc_stats, ingest_report = build_business_graph_from_docx(
                    doc_path=saved_docx_path
                )

                # Persistir metricas para que sobrevivan reruns
                st.session_state["doc_stats"] = doc_stats

                st.write("Tarea 5/6: Guardando `business_terms_review.json`.")
                progress.progress(80)

                st.write("Tarea 6/6: Guardando `business_graph.ttl` e ingiriend en graph store.")
                progress.progress(100)

                status.update(
                    label="Business graph generado correctamente.",
                    state="complete",
                    expanded=False
                )

                st.success("Business graph generado correctamente.")

                # --- Reporte de ingestión en graph store ---
                with st.expander(
                    f"📊 Graph store — {ingest_report['ingested']} triples ingeridos, "
                    f"{ingest_report['skipped']} skipped"
                ):
                    st.dataframe(
                        pd.DataFrame(ingest_report["triples"]),
                        use_container_width=True,
                        hide_index=True,
                    )

                with st.expander("Ver términos y estándares sugeridos (JSON)"):
                    st.json(review_items)

                with st.expander("Ver RDF de negocio puro (Turtle)"):
                    st.code(business_turtle, language="turtle")

            except Exception as e:
                status.update(
                    label="Error generando business graph.",
                    state="error",
                    expanded=True
                )

                st.error(f"No pude generar el business graph. Error: {e}")

    # --- Métricas del documento — se muestran siempre que existan datos ---
    # Si ya hay un business_terms_review.json pero no hay doc_stats en session_state
    # (ej: recarga de pagina), recalcular las metricas desde el JSON guardado.
    if "doc_stats" not in st.session_state and file_exists("semantic/business_terms_review.json"):
        _saved_items = load_standard_review()
        if _saved_items:
            _total_synonyms = sum(len(i.get("synonyms", [])) for i in _saved_items)
            _standard_count = sum(1 for i in _saved_items if i.get("is_standard"))
            st.session_state["doc_stats"] = {
                "titulos":            "—",
                "secciones":          "—",
                "chunks":             "—",
                "terminos_extraidos": len(_saved_items),
                "conceptos_estandar": _standard_count,
                "sinonimos":          _total_synonyms,
            }

    if "doc_stats" in st.session_state:
        _ds = st.session_state["doc_stats"]
        st.subheader("Métricas del documento")
        _mc1, _mc2, _mc3 = st.columns(3)
        _mc1.metric("Títulos (H1)", _ds["titulos"])
        _mc2.metric("Secciones", _ds["secciones"])
        _mc3.metric("Chunks al LLM", _ds["chunks"])
        _mc4, _mc5, _mc6 = st.columns(3)
        _mc4.metric("Términos extraídos", _ds["terminos_extraidos"])
        _mc5.metric("Conceptos estándar", _ds["conceptos_estandar"])
        _mc6.metric("Sinónimos", _ds["sinonimos"])

    st.caption(
        "Estado: `semantic/business_graph.ttl` existe."
        if file_exists("semantic/business_graph.ttl")
        else "Estado: business graph no generado."
    )


st.divider()


# -------------------------------------------------------------------
# 2. Revision de conceptos estandar
# -------------------------------------------------------------------

st.header("2. Revisar conceptos estandar")

st.write(
    "En esta etapa el usuario confirma que termino es el concepto estandar. "
    "Los sinonimos se conectan indirectamente al concepto estandar. "
    "Solo los conceptos estandar se mapearan luego contra metadata tecnica."
)

review_items = load_standard_review()

if not review_items:
    st.info(
        "Todavia no hay terminos para revisar. "
        "Primero ejecuta: `Leer Word y generar business graph`."
    )

else:
    review_df = pd.DataFrame(review_items)

    if "synonyms" in review_df.columns:
        review_df["synonyms"] = review_df["synonyms"].apply(
            lambda x: ", ".join(x) if isinstance(x, list) else x
        )

    edited_review_df = st.data_editor(
        review_df,
        use_container_width=True,
        num_rows="dynamic",
        column_config={
            "term_id": st.column_config.TextColumn(
                "ID",
                disabled=True
            ),
            "term_label": st.column_config.TextColumn(
                "Termino de negocio"
            ),
            "definition": st.column_config.TextColumn(
                "Definicion"
            ),
            "is_standard": st.column_config.CheckboxColumn(
                "Es concepto estandar"
            ),
            "standard_label": st.column_config.TextColumn(
                "Concepto estandar asociado"
            ),
            "synonyms": st.column_config.TextColumn(
                "Sinonimos"
            ),
            "rationale": st.column_config.TextColumn(
                "Racional IA"
            ),
            "review_status": st.column_config.SelectboxColumn(
                "Estado revision",
                options=["candidate", "approved", "rejected"]
            ),
        },
        hide_index=True
    )

    if st.button("Guardar revision de estandares", use_container_width=True):
        progress = st.progress(0)

        with st.status("Guardando revision de conceptos estandar...", expanded=True) as status:
            try:
                st.write("Tarea 1/4: Leyendo cambios hechos por el usuario.")
                progress.progress(20)

                edited_items = clean_records(edited_review_df)

                st.write("Tarea 2/4: Normalizando campos de sinonimos.")
                progress.progress(40)

                for item in edited_items:
                    item["synonyms"] = normalize_list_field(item.get("synonyms"))

                st.write("Tarea 3/4: Guardando `business_terms_review.json`.")
                progress.progress(65)

                save_standard_review(edited_items)

                st.write("Tarea 4/4: Regenerando `business_graph.ttl` desde la revision.")
                progress.progress(90)

                _, business_turtle, ingest_report = build_business_graph_from_review()

                progress.progress(100)

                status.update(
                    label="Revision de estandares guardada correctamente.",
                    state="complete",
                    expanded=False
                )

                st.success("Revision guardada y business graph regenerado.")

                with st.expander(
                    f"📊 Graph store — {ingest_report['ingested']} triples ingeridos, "
                    f"{ingest_report['skipped']} skipped"
                ):
                    st.dataframe(
                        pd.DataFrame(ingest_report["triples"]),
                        use_container_width=True,
                        hide_index=True,
                    )

                st.code(business_turtle, language="turtle")

            except Exception as e:
                status.update(
                    label="Error guardando revision de estandares.",
                    state="error",
                    expanded=True
                )

                st.error(f"No pude guardar la revision. Error: {e}")


st.divider()


# -------------------------------------------------------------------
# 3. Generar hipotesis de mappings tecnicos
# -------------------------------------------------------------------

st.header("3. Proponer mappings tecnicos candidatos")

st.write(
    "La app usa los conceptos estandar, la metadata tecnica y los perfilamientos disponibles "
    "para proponer links tecnicos. Estos links son hipotesis: no se publican hasta que el usuario los apruebe."
)

if st.button("Generar hipotesis de mappings", use_container_width=True):
    progress = st.progress(0)

    with st.status("Generando hipotesis de mappings tecnicos...", expanded=True) as status:
        try:
            st.write("Tarea 1/5: Leyendo conceptos marcados como estandar.")
            progress.progress(15)

            st.write("Tarea 2/5: Leyendo metadata tecnica y valores observados.")
            progress.progress(35)

            st.write("Tarea 3/5: Enviando contexto al LLM para proponer mappings.")
            progress.progress(55)

            mappings = generate_mapping_hypotheses()

            st.write("Tarea 4/5: Guardando `mapping_hypotheses.json`.")
            progress.progress(80)

            st.write("Tarea 5/5: Mostrando mappings candidatos para revision humana.")
            progress.progress(100)

            status.update(
                label="Mappings candidatos generados correctamente.",
                state="complete",
                expanded=False
            )

            st.success("Mappings candidatos generados.")
            st.json(mappings)

        except Exception as e:
            status.update(
                label="Error generando mappings candidatos.",
                state="error",
                expanded=True
            )

            st.error(f"No pude generar mappings candidatos. Error: {e}")


st.divider()


# -------------------------------------------------------------------
# 4. Revisar mappings tecnicos
# -------------------------------------------------------------------

st.header("4. Revisar y aprobar mappings")

st.write(
    "Solo los mappings con estado `approved` se publicaran en el grafo semantico final. "
    "El usuario puede editar tabla, columnas, valor y regla SQL."
)

mappings = load_mapping_hypotheses()

if not mappings:
    st.info(
        "Todavia no hay mappings candidatos. "
        "Primero ejecuta: `Generar hipotesis de mappings`."
    )

else:
    mappings_df = pd.DataFrame(mappings)

    if "columns" in mappings_df.columns:
        mappings_df["columns"] = mappings_df["columns"].apply(
            lambda x: ", ".join(x) if isinstance(x, list) else x
        )

    edited_mappings_df = st.data_editor(
        mappings_df,
        use_container_width=True,
        num_rows="dynamic",
        column_config={
            "mapping_id": st.column_config.TextColumn(
                "Mapping ID"
            ),
            "concept_label": st.column_config.TextColumn(
                "Concepto estandar"
            ),
            "table": st.column_config.TextColumn(
                "Tabla"
            ),
            "columns": st.column_config.TextColumn(
                "Columnas"
            ),
            "value": st.column_config.TextColumn(
                "Valor fisico"
            ),
            "sql_rule": st.column_config.TextColumn(
                "Regla SQL"
            ),
            "confidence": st.column_config.SelectboxColumn(
                "Confianza",
                options=["high", "medium", "low"]
            ),
            "rationale": st.column_config.TextColumn(
                "Racional IA"
            ),
            "mapping_status": st.column_config.SelectboxColumn(
                "Estado mapping",
                options=["candidate", "approved", "rejected"]
            ),
        },
        hide_index=True
    )

    if st.button("Guardar mappings editados", use_container_width=True):
        progress = st.progress(0)

        with st.status("Guardando mappings editados...", expanded=True) as status:
            try:
                st.write("Tarea 1/4: Leyendo cambios hechos por el usuario.")
                progress.progress(20)

                edited_mappings = clean_records(edited_mappings_df)

                st.write("Tarea 2/4: Normalizando lista de columnas.")
                progress.progress(45)

                for item in edited_mappings:
                    item["columns"] = normalize_list_field(item.get("columns"))

                st.write("Tarea 3/4: Guardando `mapping_hypotheses.json`.")
                progress.progress(75)

                save_mapping_hypotheses(edited_mappings)

                st.write("Tarea 4/4: Confirmando persistencia de mappings.")
                progress.progress(100)

                status.update(
                    label="Mappings guardados correctamente.",
                    state="complete",
                    expanded=False
                )

                st.success("Mappings guardados correctamente.")

            except Exception as e:
                status.update(
                    label="Error guardando mappings.",
                    state="error",
                    expanded=True
                )

                st.error(f"No pude guardar mappings. Error: {e}")


st.divider()


# -------------------------------------------------------------------
# 5. Publicar grafo semantico final
# -------------------------------------------------------------------

st.header("5. Publicar grafo semantico aprobado")

st.write(
    "La publicacion combina el business graph puro con los mappings aprobados. "
    "Si ya existe un grafo publicado, se detectan conflictos de reglas SQL "
    "antes de escribir al store."
)

# -------------------------------------------------------------------
# 5a. Preparar draft y detectar conflictos
# -------------------------------------------------------------------

if st.button("Preparar publicacion (detectar conflictos)", use_container_width=True):
    progress = st.progress(0)

    with st.status("Preparando draft del grafo semantico...", expanded=True) as status:
        try:
            st.write("Tarea 1/4: Leyendo business graph y mappings aprobados.")
            progress.progress(25)

            st.write("Tarea 2/4: Armando Turtle del nuevo grafo.")
            progress.progress(50)

            st.write("Tarea 3/4: Comparando reglas SQL contra el store actual.")
            progress.progress(70)

            draft_turtle, conflicts = prepare_publish_draft()

            st.session_state["publish_draft"] = draft_turtle
            st.session_state["publish_conflicts"] = conflicts

            progress.progress(100)

            if conflicts:
                status.update(
                    label=f"Draft listo — {len(conflicts)} conflicto(s) de reglas SQL detectado(s).",
                    state="complete",
                    expanded=False,
                )
                st.warning(
                    f"Se detectaron {len(conflicts)} conflicto(s) de reglas SQL. "
                    "Revisalos y confirma la resolucion antes de publicar."
                )
            else:
                status.update(
                    label="Draft listo — sin conflictos.",
                    state="complete",
                    expanded=False,
                )
                st.success("Sin conflictos detectados. Podés publicar directamente.")

        except Exception as e:
            status.update(label="Error preparando draft.", state="error", expanded=True)
            st.error(f"Error: {e}")


# -------------------------------------------------------------------
# 5b. Resolver conflictos (solo si hay)
# -------------------------------------------------------------------

_conflicts = st.session_state.get("publish_conflicts", load_conflicts())

if _conflicts:
    st.subheader("Conflictos de reglas SQL detectados")
    st.write(
        "El LLM clasificó cada conflicto. Revisá la propuesta y elegí la acción "
        "para cada concepto antes de publicar al graph store."
    )

    DECISION_OPTIONS = {
        "accept_new":     "Usar regla NUEVA",
        "keep_existing":  "Mantener regla EXISTENTE",
        "use_merged":     "Usar regla FUSIONADA (propuesta por LLM)",
        "edit":           "Editar manualmente",
    }

    DECISION_LABELS = {
        "complement": "🟡 Complementa",
        "conflict":   "🔴 Contradice",
        "redundant":  "🟢 Redundante",
    }

    updated_conflicts = []

    for idx, conflict in enumerate(_conflicts):
        llm_decision = conflict.get("llm_decision", "conflict")
        badge        = DECISION_LABELS.get(llm_decision, llm_decision)
        concept      = conflict.get("concept_label", conflict["concept_uri"])

        with st.expander(
            f"{badge}  **{concept}** — {conflict.get('llm_rationale', '')}",
            expanded=not conflict.get("resolved", False),
        ):
            col_a, col_b = st.columns(2)
            col_a.markdown("**Regla existente en el store**")
            col_a.code(conflict["rule_existing"], language="sql")
            col_b.markdown("**Regla nueva propuesta**")
            col_b.code(conflict["rule_new"], language="sql")

            if conflict.get("llm_merged"):
                st.markdown("**Regla fusionada (LLM)**")
                st.code(conflict["llm_merged"], language="sql")

            current_decision = conflict.get("user_decision") or (
                "use_merged" if llm_decision == "complement" else
                "accept_new" if llm_decision == "redundant" else
                None
            )

            user_decision = st.selectbox(
                "Tu decision",
                options=list(DECISION_OPTIONS.keys()),
                format_func=lambda k: DECISION_OPTIONS[k],
                index=list(DECISION_OPTIONS.keys()).index(current_decision)
                      if current_decision in DECISION_OPTIONS else 0,
                key=f"conflict_decision_{idx}",
            )

            user_rule = conflict.get("user_rule", "")
            if user_decision == "edit":
                user_rule = st.text_input(
                    "Regla SQL manual",
                    value=user_rule or conflict["rule_new"],
                    key=f"conflict_edit_{idx}",
                )

            updated_conflict = {
                **conflict,
                "user_decision": user_decision,
                "user_rule":     user_rule if user_decision == "edit" else None,
                "resolved":      True,
            }
            updated_conflicts.append(updated_conflict)

    if st.button("Guardar resoluciones", use_container_width=True):
        save_conflicts(updated_conflicts)
        st.session_state["publish_conflicts"] = updated_conflicts
        st.success("Resoluciones guardadas. Ya podés publicar el grafo.")
        st.rerun()

    _conflicts = updated_conflicts


# -------------------------------------------------------------------
# 5c. Publicar al store (solo si no quedan conflictos sin resolver)
# -------------------------------------------------------------------

_draft = st.session_state.get("publish_draft")
_pending = [c for c in _conflicts if not c.get("resolved", False)]

if _conflicts and _pending:
    st.warning(
        f"Faltan resolver {len(_pending)} conflicto(s) antes de publicar. "
        "Completá las decisiones arriba y guardá las resoluciones."
    )

if st.button(
    "Publicar grafo semantico al store",
    use_container_width=True,
    disabled=bool(_conflicts and _pending),
):
    progress = st.progress(0)

    with st.status("Publicando grafo semantico final...", expanded=True) as status:
        try:
            # Si no se preparó draft en esta sesion, armar uno directo
            if _draft is None:
                st.write("Tarea 1/4: Armando draft del grafo (sin conflictos previos).")
                _draft, _ = prepare_publish_draft()
            else:
                st.write("Tarea 1/4: Usando draft preparado.")
            progress.progress(25)

            st.write("Tarea 2/4: Aplicando resoluciones de conflictos.")
            progress.progress(50)

            st.write("Tarea 3/4: Borrando sqlRule antiguas e ingiriend al store.")
            progress.progress(70)

            published_turtle, ingest_report = publish_with_resolutions(
                _draft, _conflicts
            )

            # Limpiar estado de draft/conflictos de la sesion
            st.session_state.pop("publish_draft", None)
            st.session_state.pop("publish_conflicts", None)

            progress.progress(100)

            status.update(
                label="Grafo semantico publicado correctamente.",
                state="complete",
                expanded=False,
            )

            st.success("Grafo semantico publicado correctamente.")

            with st.expander(
                f"📊 Graph store — {ingest_report['ingested']} triples ingeridos, "
                f"{ingest_report['skipped']} skipped"
            ):
                st.dataframe(
                    pd.DataFrame(ingest_report["triples"]),
                    use_container_width=True,
                    hide_index=True,
                )

            with st.expander("Ver Turtle publicado"):
                st.code(published_turtle, language="turtle")

        except Exception as e:
            status.update(
                label="Error publicando grafo semantico.",
                state="error",
                expanded=True,
            )
            st.error(f"No pude publicar el grafo semantico. Error: {e}")

st.caption(
    "Estado: `semantic/published_semantic_graph.ttl` existe."
    if file_exists("semantic/published_semantic_graph.ttl")
    else "Estado: grafo semantico publicado no generado."
)


st.divider()


# -------------------------------------------------------------------
# 6. Inspeccionar assets
# -------------------------------------------------------------------

st.header("6. Inspeccionar assets")

with st.expander("Ver metadata tecnica del DWH"):
    try:
        schema = get_schema_metadata()
        st.json(schema)
    except Exception as e:
        st.warning(
            f"No pude leer metadata tecnica. Inicializa DuckDB primero. Error: {e}"
        )

with st.expander("Ver technical_profile.json"):
    path = Path("semantic/technical_profile.json")

    if path.exists():
        st.code(path.read_text(encoding="utf-8"), language="json")
    else:
        st.info("Todavia no existe `technical_profile.json`.")

with st.expander("Ver business_terms_review.json"):
    path = Path("semantic/business_terms_review.json")

    if path.exists():
        st.json(load_standard_review())
    else:
        st.info("Todavia no existe `business_terms_review.json`.")

with st.expander("Ver mapping_hypotheses.json"):
    path = Path("semantic/mapping_hypotheses.json")

    if path.exists():
        st.json(load_mapping_hypotheses())
    else:
        st.info("Todavia no existe `mapping_hypotheses.json`.")

with st.expander("Ver technical_graph.ttl"):
    path = Path("semantic/technical_graph.ttl")

    if path.exists():
        st.code(path.read_text(encoding="utf-8"), language="turtle")
    else:
        st.info("Todavia no existe `technical_graph.ttl`.")

with st.expander("Ver business_graph.ttl"):
    path = Path("semantic/business_graph.ttl")

    if path.exists():
        st.code(path.read_text(encoding="utf-8"), language="turtle")
    else:
        st.info("Todavia no existe `business_graph.ttl`.")

with st.expander("Ver published_semantic_graph.ttl"):
    path = Path("semantic/published_semantic_graph.ttl")

    if path.exists():
        st.code(path.read_text(encoding="utf-8"), language="turtle")
    else:
        st.info("Todavia no existe `published_semantic_graph.ttl`.")


st.divider()


# -------------------------------------------------------------------
# 7. Ejecutar pregunta
# -------------------------------------------------------------------

st.header("7. Ejecutar pregunta de negocio")

question = st.text_input(
    "Pregunta de negocio",
    value="Cual es la morosidad de clientes residenciales activos?"
)

use_semantic_context = st.checkbox(
    "Usar contexto semantico publicado",
    value=True
)

if st.button("Ejecutar pregunta", use_container_width=True):
    required_files = ["data/demo.duckdb"]

    if use_semantic_context:
        required_files.extend([
            "semantic/ontology.ttl",
            "semantic/technical_graph.ttl",
            "semantic/published_semantic_graph.ttl",
        ])

    missing_files = [
        file
        for file in required_files
        if not file_exists(file)
    ]

    if missing_files:
        st.error(
            "Faltan archivos necesarios. Ejecuta primero las acciones de preparacion: "
            + ", ".join(missing_files)
        )

    else:
        progress = st.progress(0)

        with st.status("Ejecutando agente Text-to-SQL...", expanded=True) as status:
            try:
                st.write("Tarea 1/3: Leyendo metadata tecnica del DWH.")
                progress.progress(25)

                if use_semantic_context:
                    st.write("Tarea 2/3: Buscando conceptos en el grafo publicado.")
                else:
                    st.write("Tarea 2/3: Modo baseline — sin grafo semantico.")
                progress.progress(55)

                result = execute_question(
                    question=question,
                    use_semantic_context=use_semantic_context
                )

                progress.progress(100)

                semantic_status = result.get("semantic_status", "baseline")

                # ── Caso bloqueado: concepto no encontrado ──────────────────
                if semantic_status == "not_found":
                    status.update(
                        label="Concepto no encontrado en el grafo.",
                        state="error",
                        expanded=False,
                    )
                    st.error(result["blocked_reason"])
                    st.info(
                        "**¿Qué hacer?**\n\n"
                        "1. Agregá la definición del término en el documento Word.\n"
                        "2. Corré **'Leer Word y generar business graph'** (paso 1.3).\n"
                        "3. Revisá los conceptos estándar (paso 2).\n"
                        "4. Generá y aprobá los mappings (pasos 3 y 4).\n"
                        "5. Publicá el grafo semántico (paso 5).\n"
                        "6. Volvé a ejecutar la pregunta."
                    )
                    if result.get("mermaid_graph"):
                        with st.expander("Ver subgrafo (vacío)"):
                            render_mermaid(result["mermaid_graph"])

                # ── Caso bloqueado: mappings no aprobados ───────────────────
                elif semantic_status == "no_rules":
                    status.update(
                        label="Conceptos encontrados, pero sin mappings aprobados.",
                        state="error",
                        expanded=False,
                    )
                    st.warning(result["blocked_reason"])
                    st.info(
                        "**¿Qué hacer?**\n\n"
                        "1. En el paso 4, cambiá el `mapping_status` a `approved` "
                        "para los mappings que quieras activar.\n"
                        "2. Guardá los mappings.\n"
                        "3. Publicá el grafo semántico (paso 5).\n"
                        "4. Volvé a ejecutar la pregunta."
                    )
                    st.subheader("Contexto semántico recuperado")
                    st.text(result["semantic_context"])
                    st.subheader("Subgrafo (sin reglas SQL)")
                    render_mermaid(result["mermaid_graph"])

                # ── Caso exitoso ─────────────────────────────────────────────
                else:
                    st.write("Tarea 3/3: SQL ejecutado contra DuckDB.")

                    if semantic_status == "ok":
                        status.update(
                            label="Pregunta ejecutada con contexto semantico.",
                            state="complete",
                            expanded=False,
                        )
                        st.success("Modo: Text-to-SQL con grafo semántico publicado.")
                    else:
                        status.update(
                            label="Pregunta ejecutada en modo baseline.",
                            state="complete",
                            expanded=False,
                        )
                        st.warning("Modo: Text-to-SQL usando solamente metadata técnica.")

                    st.subheader("SQL generado")
                    st.code(result["sql"], language="sql")

                    st.subheader("Resultado")
                    st.dataframe(result["result"], use_container_width=True)

                    if semantic_status == "ok":
                        st.subheader("Contexto semantico recuperado")
                        st.text(result["semantic_context"])

                        st.subheader("Subgrafo utilizado")
                        render_mermaid(result["mermaid_graph"])

                        st.subheader("Mensaje de valor")
                        st.success(
                            "La pregunta puede usar sinónimos, pero el agente resuelve "
                            "contra conceptos estándar y mappings técnicos aprobados."
                        )
                    else:
                        st.subheader("Mensaje de valor")
                        st.info(
                            "En este modo el agente solo conoce metadata técnica. "
                            "No usa conceptos estándar ni mappings publicados."
                        )

            except Exception as e:
                status.update(
                    label="Error ejecutando pregunta.",
                    state="error",
                    expanded=True
                )

                st.error(f"No pude ejecutar la pregunta. Error: {e}")