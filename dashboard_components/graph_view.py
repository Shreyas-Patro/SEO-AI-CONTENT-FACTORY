"""
Streamlit dashboard component for the knowledge graph.

Drop into dashboard.py with:
    from dashboard_components.graph_view import render_graph_view
    render_graph_view()
"""

import os
import streamlit as st
import streamlit.components.v1 as components
import tempfile
from pathlib import Path

from db.graph_ops import load_graph, graph_stats, get_nodes_by_type
from viz.graph_viewer import export_to_html


def render_graph_view():
    st.markdown("###  Knowledge Graph")

    G = load_graph()
    stats = graph_stats(G)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total nodes", stats["total_nodes"])
    c2.metric("Total edges", stats["total_edges"])

    type_counts = {}
    for n, data in G.nodes(data=True):
        t = data.get("node_type", "unknown")
        type_counts[t] = type_counts.get(t, 0) + 1
    c3.metric("Locations", type_counts.get("location", 0))
    c4.metric("Facts", type_counts.get("fact", 0))

    if stats["total_nodes"] == 0:
        st.info("Graph is empty — ingest a research document to populate.")
        return

    # ─── Interactive viewer ──────────────────────────────────────────────
    st.markdown("---")
    st.markdown("#### Interactive view")

    fc1, fc2 = st.columns([2, 1])
    filter_type = fc1.selectbox(
        "Filter by node type",
        ["all"] + sorted(type_counts.keys()),
        key="graph_filter",
    )
    max_nodes = fc2.slider("Max nodes to render", 50, 1000, 200, key="graph_max_nodes")

    if st.button("🎨 Render graph", key="graph_render_btn"):
        with tempfile.NamedTemporaryFile(
            suffix=".html", delete=False, mode="w", encoding="utf-8"
        ) as tmp:
            tmp_path = tmp.name

        with st.spinner("Rendering..."):
            export_to_html(
                tmp_path,
                filter_node_type=None if filter_type == "all" else filter_type,
                max_nodes=max_nodes,
            )

        try:
            html_content = Path(tmp_path).read_text(encoding="utf-8")
            components.html(html_content, height=820, scrolling=False)
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    # ─── Type breakdown ──────────────────────────────────────────────────
    st.markdown("#### Nodes by type")
    for ntype, count in sorted(type_counts.items(), key=lambda x: -x[1]):
        with st.expander(f"{ntype} — {count} nodes"):
            sample = get_nodes_by_type(G, ntype)[:20]
            for n in sample:
                st.caption(f"`{n['node_id']}` — {n.get('label', '—')[:80]}")
            if len(sample) >= 20:
                st.caption(f"... and {count - 20} more")

    # ─── Micromarket fact lookup ──────────────────────────────────────────────
    st.markdown("---")
    st.markdown("#### 🔍 Fact Lookup by Micromarket")
    st.caption("Search the knowledge base for facts about a specific locality.")

    lookup_col, btn_col = st.columns([3, 1])
    micromarket_query = lookup_col.text_input(
        "Micromarket / locality name",
        placeholder="e.g. HSR Layout, Koramangala, Whitefield",
        key="mm_lookup_query",
    )
    limit_n = btn_col.number_input("Max facts", min_value=5, max_value=200, value=30,
                                   key="mm_lookup_limit")

    if micromarket_query.strip():
        from db.sqlite_ops import get_facts

        cat_options = ["all", "property", "legal", "finance",
                       "lifestyle", "infrastructure", "demographic", "other"]
        cat_filter = st.selectbox("Filter by category", cat_options, key="mm_cat_filter")

        facts = get_facts(
            location=micromarket_query.strip(),
            category=None if cat_filter == "all" else cat_filter,
            limit=int(limit_n),
        )

        if not facts:
            st.warning(f"No facts found for '{micromarket_query}'. Try a broader name.")
        else:
            CAT_COLOR = {
                "property": "#3b82f6", "legal": "#8b5cf6", "finance": "#f59e0b",
                "lifestyle": "#10b981", "infrastructure": "#ef4444",
                "demographic": "#06b6d4", "other": "#6b7280",
            }
            st.caption(f"{len(facts)} fact(s) found for **{micromarket_query}**")
            for f in facts:
                cat = f.get("category", "other")
                color = CAT_COLOR.get(cat, "#6b7280")
                badge = (
                    f"<span style='background:{color};color:white;padding:2px 8px;"
                    f"border-radius:10px;font-size:0.75em'>{cat}</span>"
                )
                label = (f.get("content") or "")[:120]
                with st.expander(label + ("..." if len(f.get("content","")) > 120 else ""), expanded=False):
                    st.markdown(badge, unsafe_allow_html=True)
                    st.markdown(f"**{f.get('content', '')}**")
                    vq = f.get("verbatim_quote", "")
                    if vq:
                        st.markdown(
                            f"<blockquote style='border-left:3px solid {color};"
                            f"padding-left:10px;color:#6b7280;font-size:0.9em'>"
                            f"<em>{vq}</em></blockquote>",
                            unsafe_allow_html=True,
                        )
                    src = f.get("source_title") or f.get("source_url") or "—"
                    conf = f.get("confidence", 0) or 0
                    verified = "✓ verified" if f.get("verified") else "unverified"
                    st.caption(f"Source: {src} | Confidence: {conf:.2f} | {verified}")