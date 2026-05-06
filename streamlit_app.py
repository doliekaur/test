import streamlit as st
import json
import pandas as pd
from snowflake.snowpark.context import get_active_session

session = get_active_session()

st.set_page_config(page_title="Semantic Generator", layout="wide")

st.markdown("""
<style>
    .sg-header { background: linear-gradient(135deg, #1a1a2e, #16213e, #0f3460); color: white; padding: 1.5rem 2rem; border-radius: 12px; margin-bottom: 1.5rem; }
    .sg-header h1 { margin: 0; font-size: 1.8rem; }
    .sg-header p { margin: 0.3rem 0 0 0; opacity: 0.85; }
    .sg-section { font-size: 1.1rem; font-weight: 600; color: #1a1a2e; margin: 1rem 0 0.5rem 0; border-bottom: 2px solid #0f3460; padding-bottom: 0.3rem; }
    .issue-card { background: #FEF3C7; border-left: 4px solid #D97706; padding: 0.8rem 1rem; border-radius: 8px; margin-bottom: 0.5rem; }
    .success-card { background: #D1FAE5; border-left: 4px solid #059669; padding: 0.8rem 1rem; border-radius: 8px; margin-bottom: 0.5rem; }
</style>
""", unsafe_allow_html=True)

st.markdown("""
<div class="sg-header">
    <h1>Semantic Generator & Data Quality Analyzer</h1>
    <p>Analyze schemas, detect missing tests, generate semantic views, metrics & documentation</p>
</div>
""", unsafe_allow_html=True)

if 'selected_tables' not in st.session_state:
    st.session_state.selected_tables = []
if 'analysis_results' not in st.session_state:
    st.session_state.analysis_results = None


def get_databases():
    result = session.sql("SHOW DATABASES").collect()
    return [row[1] for row in result]


def get_schemas(database):
    result = session.sql(f"SHOW SCHEMAS IN DATABASE {database}").collect()
    return [row[1] for row in result]


def get_tables(database, schema):
    t_result = session.sql(f"SHOW TABLES IN {database}.{schema}").collect()
    v_result = session.sql(f"SHOW VIEWS IN {database}.{schema}").collect()
    tables = pd.DataFrame({'name': [row[1] for row in t_result], 'type': 'TABLE'})
    views = pd.DataFrame({'name': [row[1] for row in v_result], 'type': 'VIEW'})
    return pd.concat([tables, views], ignore_index=True)


def safe_select(df, cols):
    available = [c for c in cols if c in df.columns]
    return df[available] if available else df


def get_columns(database, schema, table):
    try:
        df = session.sql(f"DESCRIBE TABLE {database}.{schema}.{table}").to_pandas()
        df.columns = [str(c).strip('"').lower().replace(' ', '_') for c in df.columns]
        return df
    except Exception:
        return pd.DataFrame()


def get_table_sample(database, schema, table, limit=5):
    return session.sql(f"SELECT * FROM {database}.{schema}.{table} LIMIT {limit}").to_pandas()


def get_row_count(database, schema, table):
    result = session.sql(f"SELECT COUNT(*) AS CNT FROM {database}.{schema}.{table}").collect()
    return int(result[0][0])


def ai_complete(prompt):
    escaped = prompt.replace("'", "''")
    result = session.sql(f"SELECT SNOWFLAKE.CORTEX.COMPLETE('mistral-large2', '{escaped}') AS RESULT").to_pandas()
    return result['RESULT'].iloc[0]


def parse_json_response(raw):
    try:
        if '```' in raw:
            raw = raw.split('```json')[-1].split('```')[0] if '```json' in raw else raw.split('```')[-2]
        return json.loads(raw.strip())
    except Exception:
        return None


with st.sidebar:
    st.markdown("### Configuration")
    st.divider()

    databases = get_databases()
    sel_db = st.selectbox("Database", databases)

    if sel_db:
        schemas = get_schemas(sel_db)
        sel_schema = st.selectbox("Schema", schemas)

        if sel_schema:
            tables_df = get_tables(sel_db, sel_schema)
            if len(tables_df) > 0:
                table_options = [f"{r['name']} ({r['type']})" for _, r in tables_df.iterrows()]
                selected = st.multiselect("Select Tables/Views", table_options)
                st.session_state.selected_tables = [s.split(" (")[0] for s in selected]

    st.divider()
    st.markdown("### Features")
    features = st.multiselect(
        "Enable",
        ["Missing Tests Detection", "Improvement Suggestions", "Logic Explanation",
         "Semantic View Generation", "Metrics & Dimensions", "Documentation"],
        default=["Missing Tests Detection", "Semantic View Generation", "Metrics & Dimensions"]
    )

tabs = st.tabs(["Schema Analysis", "Test Coverage", "Semantic View", "Documentation"])

with tabs[0]:
    st.markdown('<div class="sg-section">Schema Analysis</div>', unsafe_allow_html=True)

    if st.session_state.selected_tables and sel_db and sel_schema:
        for table_name in st.session_state.selected_tables:
            with st.expander(f"**{sel_db}.{sel_schema}.{table_name}**", expanded=True):
                cols_df = get_columns(sel_db, sel_schema, table_name)

                if cols_df.empty:
                    st.warning(f"Could not describe `{sel_db}.{sel_schema}.{table_name}`. Table may not exist or access is denied.")
                    continue

                col1, col2, col3 = st.columns(3)
                col1.metric("Columns", len(cols_df))
                try:
                    rc = get_row_count(sel_db, sel_schema, table_name)
                    col2.metric("Rows", f"{rc:,}")
                except Exception:
                    col2.metric("Rows", "N/A")
                col3.metric("Type", "TABLE")

                display_cols = [c for c in ['name', 'type', 'kind', 'null?', 'default', 'comment'] if c in cols_df.columns]
                st.dataframe(cols_df[display_cols] if display_cols else cols_df, use_container_width=True)

                if st.button(f"Explain Logic - {table_name}", key=f"explain_{table_name}"):
                    col_info = safe_select(cols_df, ['name', 'type']).to_dict('records')
                    prompt = f"""Analyze this table schema and explain its likely business purpose and logic.
Table: {sel_db}.{sel_schema}.{table_name}
Columns: {json.dumps(col_info)}

Return a JSON object with keys:
- purpose: string (1-2 sentences about business purpose)
- relationships: array of strings (likely relationships to other tables)
- data_patterns: array of strings (observed data patterns from column names)
- recommendations: array of strings (schema improvement suggestions)"""

                    with st.spinner("Analyzing with Cortex AI..."):
                        raw = ai_complete(prompt)
                        result = parse_json_response(raw)
                        if result:
                            st.markdown(f"**Purpose:** {result.get('purpose', 'N/A')}")
                            if result.get('relationships'):
                                st.markdown("**Likely Relationships:**")
                                for r in result['relationships']:
                                    st.markdown(f"- {r}")
                            if result.get('data_patterns'):
                                st.markdown("**Data Patterns:**")
                                for p in result['data_patterns']:
                                    st.markdown(f"- {p}")
                            if result.get('recommendations'):
                                st.markdown("**Recommendations:**")
                                for rec in result['recommendations']:
                                    st.markdown(f"- {rec}")
                        else:
                            st.text(raw)
    else:
        st.info("Select tables from the sidebar to begin analysis.")

with tabs[1]:
    st.markdown('<div class="sg-section">Test Coverage & Missing Tests</div>', unsafe_allow_html=True)

    if st.session_state.selected_tables and sel_db and sel_schema:
        if st.button("Detect Missing Tests & Suggest Improvements", type="primary"):
            for table_name in st.session_state.selected_tables:
                cols_df = get_columns(sel_db, sel_schema, table_name)
                if cols_df.empty:
                    st.warning(f"Skipping `{table_name}` - not accessible.")
                    continue
                col_info = safe_select(cols_df, ['name', 'type', 'null?']).to_dict('records')

                prompt = f"""You are a dbt testing expert. Analyze this table and suggest comprehensive dbt tests.
Table: {sel_db}.{sel_schema}.{table_name}
Columns: {json.dumps(col_info)}

Return ONLY a valid JSON object with:
- missing_tests: array of objects with keys (column, test_type, reason, priority[HIGH/MEDIUM/LOW])
- dbt_yaml: string containing the dbt schema.yml test configuration for this model
- improvement_suggestions: array of strings"""

                with st.spinner(f"Analyzing {table_name}..."):
                    raw = ai_complete(prompt)
                    result = parse_json_response(raw)

                    st.markdown(f"### {table_name}")
                    if result:
                        if result.get('missing_tests'):
                            st.markdown("**Missing Tests:**")
                            for test in result['missing_tests']:
                                priority = test.get('priority', 'MEDIUM')
                                color = {"HIGH": "#DC2626", "MEDIUM": "#EA580C", "LOW": "#CA8A04"}.get(priority, "#6B7280")
                                label = {"HIGH": "HIGH", "MEDIUM": "MED", "LOW": "LOW"}.get(priority, "?")
                                st.markdown(f'<span style="background-color:{color};color:white;padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600;">{label}</span> **{test.get("column", "N/A")}** - `{test.get("test_type", "N/A")}` - {test.get("reason", "")}', unsafe_allow_html=True)

                        if result.get('dbt_yaml'):
                            st.markdown("**Suggested dbt YAML:**")
                            st.code(result['dbt_yaml'], language='yaml')

                        if result.get('improvement_suggestions'):
                            st.markdown("**Improvement Suggestions:**")
                            for s in result['improvement_suggestions']:
                                st.markdown(f"- {s}")
                    else:
                        st.text(raw)
                    st.divider()
    else:
        st.info("Select tables from the sidebar.")

with tabs[2]:
    st.markdown('<div class="sg-section">Semantic View Generator</div>', unsafe_allow_html=True)

    if st.session_state.selected_tables and sel_db and sel_schema:
        sv_name = st.text_input("Semantic View Name", value="MY_SEMANTIC_VIEW")
        target_db = st.text_input("Target Database", value=sel_db)
        target_schema = st.text_input("Target Schema", value=sel_schema)

        if st.button("Generate Semantic View", type="primary"):
            all_columns = {}
            for table_name in st.session_state.selected_tables:
                cols_df = get_columns(sel_db, sel_schema, table_name)
                if not cols_df.empty:
                    all_columns[table_name] = safe_select(cols_df, ['name', 'type', 'null?', 'comment']).to_dict('records')

            prompt = f"""You are a Snowflake semantic view expert. Generate a CREATE SEMANTIC VIEW statement.

Database: {sel_db}
Schema: {sel_schema}
Tables and their columns:
{json.dumps(all_columns, indent=2)}

Requirements:
1. Use fully qualified table names ({sel_db}.{sel_schema}.TABLE_NAME)
2. Identify primary keys from column names (columns ending in _ID, _KEY, etc.)
3. Identify relationships between tables based on matching column names
4. Define meaningful dimensions (dates, categories, names, etc.)
5. Define useful metrics (counts, sums, averages of numeric columns)
6. Define facts for intermediate calculations
7. Add comments and synonyms for discoverability
8. Name the semantic view: {target_db}.{target_schema}.{sv_name}

Return ONLY a valid JSON object with:
- create_statement: string (the full CREATE OR REPLACE SEMANTIC VIEW SQL)
- dimensions: array of objects (name, table, expression, comment)
- metrics: array of objects (name, table, expression, comment)
- facts: array of objects (name, table, expression, comment)
- relationships: array of objects (name, from_table, to_table, description)"""

            with st.spinner("Generating semantic view with Cortex AI..."):
                raw = ai_complete(prompt)
                result = parse_json_response(raw)

                if result:
                    if result.get('create_statement'):
                        st.markdown("**Generated CREATE SEMANTIC VIEW:**")
                        st.code(result['create_statement'], language='sql')

                        if st.button("Execute CREATE SEMANTIC VIEW"):
                            try:
                                session.sql(result['create_statement']).collect()
                                st.success(f"Semantic view {target_db}.{target_schema}.{sv_name} created successfully!")
                            except Exception as e:
                                st.error(f"Error: {str(e)}")

                    col1, col2, col3 = st.columns(3)
                    with col1:
                        st.markdown("**Dimensions:**")
                        if result.get('dimensions'):
                            for d in result['dimensions']:
                                st.markdown(f"- `{d.get('name')}`: {d.get('comment', d.get('expression', ''))}")
                    with col2:
                        st.markdown("**Metrics:**")
                        if result.get('metrics'):
                            for m in result['metrics']:
                                st.markdown(f"- `{m.get('name')}`: {m.get('comment', m.get('expression', ''))}")
                    with col3:
                        st.markdown("**Facts:**")
                        if result.get('facts'):
                            for f in result['facts']:
                                st.markdown(f"- `{f.get('name')}`: {f.get('comment', f.get('expression', ''))}")

                    if result.get('relationships'):
                        st.markdown("**Relationships:**")
                        for r in result['relationships']:
                            st.markdown(f"- {r.get('name')}: {r.get('from_table')} -> {r.get('to_table')} ({r.get('description', '')})")
                else:
                    st.text(raw)
    else:
        st.info("Select tables from the sidebar.")

with tabs[3]:
    st.markdown('<div class="sg-section">Auto-Generated Documentation</div>', unsafe_allow_html=True)

    if st.session_state.selected_tables and sel_db and sel_schema:
        doc_format = st.selectbox("Documentation Format", ["Markdown", "HTML", "YAML"])

        if st.button("Generate Documentation", type="primary"):
            all_info = {}
            for table_name in st.session_state.selected_tables:
                cols_df = get_columns(sel_db, sel_schema, table_name)
                if not cols_df.empty:
                    all_info[table_name] = {
                        "columns": safe_select(cols_df, ['name', 'type', 'null?', 'comment']).to_dict('records'),
                    }
                    try:
                        all_info[table_name]["row_count"] = get_row_count(sel_db, sel_schema, table_name)
                    except Exception:
                        all_info[table_name]["row_count"] = "unknown"

            prompt = f"""Generate comprehensive data documentation in {doc_format} format.

Database: {sel_db}
Schema: {sel_schema}
Tables: {json.dumps(all_info, indent=2)}

Include:
1. Overview section with schema description
2. For each table: purpose, column descriptions, data types, nullability
3. Entity relationship descriptions
4. Data dictionary
5. Usage examples (sample queries)
6. Data quality notes (nullable columns, potential issues)

Return the documentation as a single string in {doc_format} format. Return ONLY the documentation content, no JSON wrapping."""

            with st.spinner("Generating documentation..."):
                raw = ai_complete(prompt)
                if doc_format == "Markdown":
                    st.markdown(raw)
                elif doc_format == "HTML":
                    st.markdown(raw, unsafe_allow_html=True)
                else:
                    st.code(raw, language='yaml')

                st.download_button(
                    "Download Documentation",
                    raw,
                    file_name=f"{sel_db}_{sel_schema}_docs.{'md' if doc_format == 'Markdown' else 'html' if doc_format == 'HTML' else 'yaml'}",
                    mime="text/plain"
                )
    else:
        st.info("Select tables from the sidebar.")
