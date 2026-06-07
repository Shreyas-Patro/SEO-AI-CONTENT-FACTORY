"""
dashboard_components/output_viewer.py — lean version.

Improvements over v1:
  • All DB queries cached with TTL=5s
  • Pagination — render only 5 articles per page (configurable)
  • Lazy zip — built only when user clicks "Generate zip", not on every rerun
  • Pause-auto-refresh toggle — stops the runaway rerun loop when reading
  • Stage timeline only fetched when user opens article (uses session_state cache)
"""
import streamlit as st
import json
import io
import zipfile
from datetime import datetime

from db.sqlite_ops import db_conn


PAGE_SIZE = 5


# ────────────────────────────────────────────────────────────────────────────
# Cached DB layer
# ────────────────────────────────────────────────────────────────────────────
@st.cache_data(ttl=5, show_spinner=False)
def _fetch_runs():
    with db_conn() as conn:
        cur = conn.execute(
            "SELECT id, topic, created_at, status FROM pipeline_runs "
            "ORDER BY created_at DESC LIMIT 50"
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


@st.cache_data(ttl=5, show_spinner=False)
def _fetch_clusters_for_run(run_id):
    with db_conn() as conn:
        if run_id and run_id != "all":
            cur = conn.execute(
                "SELECT cluster_id FROM pipeline_runs WHERE id = ?", (run_id,)
            )
            row = cur.fetchone()
            cluster_ids = [row[0]] if row and row[0] else []
        else:
            cur = conn.execute("SELECT id FROM clusters ORDER BY rowid DESC LIMIT 50")
            cluster_ids = [r[0] for r in cur.fetchall()]

        if not cluster_ids:
            return []
        placeholders = ",".join("?" for _ in cluster_ids)
        cur = conn.execute(
            f"SELECT * FROM clusters WHERE id IN ({placeholders})",
            cluster_ids,
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


@st.cache_data(ttl=5, show_spinner=False)
def _fetch_articles(cluster_id, status, atype):
    sql = "SELECT * FROM articles WHERE 1=1"
    params = []
    if cluster_id and cluster_id != "all":
        sql += " AND cluster_id = ?"
        params.append(cluster_id)
    if status and status != "all":
        sql += " AND status = ?"
        params.append(status)
    if atype and atype != "all":
        sql += " AND article_type = ?"
        params.append(atype)
    sql += " ORDER BY created_at DESC"

    with db_conn() as conn:
        cur = conn.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


@st.cache_data(ttl=5, show_spinner=False)
def _fetch_stages(article_id):
    try:
        with db_conn() as conn:
            cur = conn.execute(
                "SELECT agent_name, status, started_at, finished_at, "
                "cost_usd, error FROM agent_runs WHERE article_id = ? "
                "ORDER BY started_at ASC",
                (article_id,),
            )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception:
        return []


# ────────────────────────────────────────────────────────────────────────────
# Markdown export
# ────────────────────────────────────────────────────────────────────────────
def _maybe_json(v):
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return v
    return None


def _build_markdown(article):
    title = (article.get("title") or "Untitled").replace('"', '\\"')
    slug = article.get("slug") or "untitled"
    atype = article.get("article_type") or "spoke"
    target_kw = _maybe_json(article.get("target_keywords")) or {}
    meta = _maybe_json(article.get("meta")) or {}

    fm = ["---", f'title: "{title}"', f"slug: {slug}", f"url: /{slug}",
          f"article_type: {atype}"]
    if article.get("cluster_id"): fm.append(f"cluster_id: {article['cluster_id']}")
    if article.get("status"): fm.append(f"status: {article['status']}")
    if article.get("word_count"): fm.append(f"word_count: {article['word_count']}")
    if article.get("brand_score") is not None: fm.append(f"brand_score: {article['brand_score']}")
    if article.get("fact_score") is not None: fm.append(f"fact_score: {article['fact_score']}")
    fcs = article.get("fact_check_score")
    if fcs is not None: fm.append(f"sourced_pct: {round(float(fcs), 4)}")
    tc = article.get("total_claims_checked")
    if tc: fm.append(f"claims_checked: {tc}")
    uc = article.get("unsourced_claims_count")
    if uc: fm.append(f"unsourced_claims: {uc}")
    if article.get("readability") is not None: fm.append(f"readability: {article['readability']}")
    if isinstance(target_kw, dict) and target_kw.get("primary"):
        fm.append(f"primary_keyword: {target_kw['primary']}")
    meta_desc = article.get("meta_description") or (isinstance(meta, dict) and meta.get("meta_description")) or ""
    if meta_desc:
        fm.append(f'description: "{meta_desc.replace(chr(34), chr(92)+chr(34))}"')
    if isinstance(meta, dict):
        kws = meta.get("keywords") or meta.get("focus_keyword") or ""
        if isinstance(kws, list):
            kws = ", ".join(kws)
        if kws:
            fm.append(f"seo_keywords: {kws}")
        excerpt = meta.get("seo_excerpt", "")
        if excerpt:
            fm.append(f'seo_excerpt: "{excerpt.replace(chr(34), chr(92)+chr(34))}"')
    fm.append("---\n")

    body = article.get("content_md") or article.get("content") or ""
    return "\n".join(fm) + "\n" + body


# ────────────────────────────────────────────────────────────────────────────
# Stage timeline
# ────────────────────────────────────────────────────────────────────────────
STAGE_ORDER = ["lead_writer", "fact_verifier", "brand_auditor", "rewriter", "meta_tagger"]
STAGE_EMOJI = {"lead_writer": "✍️", "fact_verifier": "🔍", "brand_auditor": "🎨",
               "rewriter": "🔄", "meta_tagger": "🏷️"}
STAGE_COLOR = {"completed": "#10b981", "running": "#3b82f6", "failed": "#ef4444"}


def _render_stage_timeline(stages):
    if not stages:
        st.caption("No stage history recorded yet.")
        return
    by_agent = {}
    for s in stages:
        by_agent.setdefault(s.get("agent_name", "?"), []).append(s)

    cols = st.columns(len(STAGE_ORDER))
    for i, agent in enumerate(STAGE_ORDER):
        with cols[i]:
            runs = by_agent.get(agent, [])
            emoji = STAGE_EMOJI.get(agent, "•")
            if not runs:
                st.markdown(
                    f"<div style='text-align:center;opacity:0.3'>"
                    f"<div style='font-size:22px'>{emoji}</div>"
                    f"<div style='font-size:11px'>{agent}</div>"
                    f"<div style='font-size:10px;color:#888'>not run</div></div>",
                    unsafe_allow_html=True)
            else:
                last = runs[-1]
                cnt = len(runs)
                color = STAGE_COLOR.get(last.get("status", "completed"), "#6b7280")
                badge = f" ×{cnt}" if cnt > 1 else ""
                st.markdown(
                    f"<div style='text-align:center'>"
                    f"<div style='font-size:22px'>{emoji}</div>"
                    f"<div style='font-size:11px;font-weight:600'>{agent}{badge}</div>"
                    f"<div style='font-size:10px;color:{color}'>● {last.get('status')}</div>"
                    f"</div>",
                    unsafe_allow_html=True)


# ────────────────────────────────────────────────────────────────────────────
# Meta tab
# ────────────────────────────────────────────────────────────────────────────
def _render_meta_tab(article):
    meta = _maybe_json(article.get("schema_json")) or {}
    if not meta:
        st.caption("Meta tagger hasn't run yet.")
        return

    # ── Core SEO fields ──────────────────────────────────────────────────────
    mt = article.get("meta_title") or meta.get("meta_title", "")
    md = article.get("meta_description") or meta.get("meta_description", "")
    if mt:
        st.markdown(f"**Meta title** ({len(mt)} chars)")
        st.code(mt, language=None)
    if md:
        st.markdown(f"**Meta description** ({len(md)} chars)")
        st.code(md, language=None)

    # ── SEO excerpt ───────────────────────────────────────────────────────────
    excerpt = meta.get("seo_excerpt", "")
    if excerpt:
        st.markdown(f"**SEO excerpt** ({len(excerpt)} chars)")
        st.code(excerpt, language=None)

    # ── SEO keywords (copy-paste ready) ──────────────────────────────────────
    st.markdown("**SEO keywords**")
    focus = meta.get("focus_keyword", "")
    kws = meta.get("keywords", [])
    if isinstance(kws, list):
        kws_str = ", ".join(kws)
    else:
        kws_str = str(kws)
    if focus:
        st.caption(f"Focus keyword: **{focus}**")
    if kws_str:
        st.code(kws_str, language=None)

    # ── Semantic / LSI keywords ───────────────────────────────────────────────
    sem = meta.get("semantic_keywords", [])
    if sem:
        if isinstance(sem, list):
            sem_str = ", ".join(sem)
        else:
            sem_str = str(sem)
        st.markdown("**Semantic / LSI keywords**")
        st.code(sem_str, language=None)

    # ── Key takeaways ─────────────────────────────────────────────────────────
    takeaways = meta.get("key_takeaways", [])
    if takeaways:
        st.markdown("**Key takeaways**")
        for t in takeaways:
            st.markdown(f"- {t}")

    # ── Tags ──────────────────────────────────────────────────────────────────
    tags = meta.get("tags", [])
    if tags:
        tag_str = ", ".join(tags) if isinstance(tags, list) else str(tags)
        st.markdown("**Tags**")
        st.code(tag_str, language=None)

    # ── Rest of meta in expander ──────────────────────────────────────────────
    skip = {"meta_title", "meta_description", "seo_excerpt", "focus_keyword",
            "keywords", "semantic_keywords", "key_takeaways", "tags"}
    rest = {k: v for k, v in meta.items() if k not in skip}
    if rest:
        with st.expander("Full meta JSON (schema markup, OG, etc.)"):
            st.code(json.dumps(rest, indent=2, default=str), language="json")


# ────────────────────────────────────────────────────────────────────────────
# KB Facts tab — sourced citations from research documents
# ────────────────────────────────────────────────────────────────────────────
def _render_kb_facts_tab(article_id):
    """Show all KB facts cited by this article, grouped by source document."""
    from db.sqlite_ops import get_fact_citations_for_article

    citations = get_fact_citations_for_article(article_id)
    if not citations:
        st.info("No KB fact citations recorded yet. Run the fact verifier to populate.")
        return

    st.caption(f"{len(citations)} sourced citation(s) from research documents")

    # Group by source document
    by_source = {}
    for c in citations:
        src = c.get("source_title") or "Unknown source"
        by_source.setdefault(src, []).append(c)

    for source, items in sorted(by_source.items(), key=lambda x: -len(x[1])):
        with st.expander(f"📄 **{source}** — {len(items)} citation(s)", expanded=False):
            for c in items:
                st.markdown(f"**Claim:** {c.get('claim_text', '')}")
                vq = c.get("verbatim_quote", "")
                if vq:
                    st.markdown(
                        f"<blockquote style='border-left:3px solid #10b981;"
                        f"padding-left:10px;color:#6b7280;font-size:0.9em'>"
                        f"<em>{vq}</em></blockquote>",
                        unsafe_allow_html=True,
                    )
                fid = c.get("fact_id")
                if fid:
                    st.caption(f"Fact ID: `{fid}`")
                st.divider()


# ────────────────────────────────────────────────────────────────────────────
# Fact Check tab
# ────────────────────────────────────────────────────────────────────────────
def _render_fact_check_tab(article):
    """Render the per-claim fact check panel for one article."""
    import json as _json
    from db.sqlite_ops import resolve_verification, get_verifications_for_article

    article_id = article.get("id")

    fs = article.get("fact_check_score")
    sourced_n = article.get("sourced_claims_count") or 0
    unsourced_n = article.get("unsourced_claims_count") or 0
    conflicting_n = article.get("conflicting_claims_count") or 0
    total_n = article.get("total_claims_checked") or 0

    if total_n == 0:
        st.info("Fact verifier has not run on this article yet. "
                "Run Layer 3 or re-run the fact_verifier agent.")
        return

    pct = fs if fs is not None else 0.0
    st.progress(pct, text=f"{pct:.0%} sourced from research docs ({sourced_n}/{total_n} claims)")

    mc1, mc2, mc3 = st.columns(3)
    mc1.metric("Sourced", sourced_n, help="Claims backed by research docs in the KB")
    mc2.metric("Unsourced", unsourced_n,
               delta=f"-{unsourced_n}" if unsourced_n else None,
               delta_color="inverse",
               help="Claims with no matching KB fact")
    mc3.metric("Conflicting", conflicting_n,
               delta=f"-{conflicting_n}" if conflicting_n else None,
               delta_color="inverse",
               help="Claims where KB fact has different numbers")

    if conflicting_n == 0 and unsourced_n == 0:
        st.success("All factual claims in this article are sourced from research documents.")

    st.divider()

    flagged_raw = article.get("flagged_claims")
    all_claims = []
    if flagged_raw:
        try:
            all_claims = _json.loads(flagged_raw) if isinstance(flagged_raw, str) else flagged_raw
        except Exception:
            all_claims = []

    if not all_claims:
        st.caption("No claim-level detail stored. Re-run the fact_verifier agent to populate.")
        return

    fc1, fc2 = st.columns([2, 1])
    with fc1:
        filter_status = st.selectbox(
            "Show claims with status",
            ["unsourced + conflicting only", "all claims"],
            key=f"fc_filter_{article_id}",
        )
    with fc2:
        st.caption(f"{len(all_claims)} total claims")

    display_claims = (
        [c for c in all_claims if c.get("status") != "sourced"]
        if filter_status == "unsourced + conflicting only"
        else all_claims
    )

    if not display_claims:
        st.success("No unsourced or conflicting claims to review.")
        return

    STATUS_ICON = {"sourced": "✅", "unsourced": "⚠️", "conflicting": "❌"}

    for i, claim in enumerate(display_claims):
        status = claim.get("status", "unsourced")
        icon = STATUS_ICON.get(status, "?")
        claim_text = claim.get("claim_text", "")
        reason = claim.get("reason", "")
        kb_text = claim.get("kb_fact_text", "")
        category = claim.get("category", "")
        numeric = claim.get("numeric_value", "")

        with st.expander(
            f"{icon} [{status.upper()}] {claim_text[:120]}{'...' if len(claim_text) > 120 else ''}",
            expanded=(status == "conflicting"),
        ):
            st.markdown(f"**Full claim:** {claim_text}")
            if category:
                st.caption(f"Category: {category}" + (f" | Numeric value: {numeric}" if numeric else ""))
            if reason:
                st.caption(f"Reason: {reason}")

            if kb_text:
                if status == "conflicting":
                    st.error(f"**KB says:** {kb_text}")
                else:
                    st.info(f"**KB source:** {kb_text}")

            kb_fact_id = claim.get("kb_fact_id")
            if kb_fact_id:
                try:
                    from db.sqlite_ops import get_fact_by_id
                    fact = get_fact_by_id(kb_fact_id)
                    if fact:
                        with st.expander("📄 Full citation chain", expanded=False):
                            st.markdown("**Fact in KB (paraphrase):**")
                            st.markdown(f"> {fact.get('content', '')}")
                            if fact.get("verbatim_quote"):
                                st.markdown("**Verbatim quote from research doc:**")
                                st.markdown(f"*\"{fact['verbatim_quote']}\"*")
                            st.caption(
                                f"Source document: **{fact.get('source_title', '?')}** | "
                                f"Chunk {fact.get('chunk_index', '?')} | "
                                f"Fact ID: `{kb_fact_id}`"
                            )
                except Exception:
                    pass

            if status in ("unsourced", "conflicting"):
                st.markdown("---")
                ac1, ac2 = st.columns(2)
                with ac1:
                    if st.button("✅ Mark as verified externally",
                                 key=f"verify_{article_id}_{i}",
                                 use_container_width=True):
                        queue_items = get_verifications_for_article(article_id)
                        for qi in queue_items:
                            if (qi.get("claim_text") == claim_text
                                    and qi.get("status") == "pending"):
                                resolve_verification(qi["id"], resolved_by="human_viewer")
                                break
                        st.success("Marked as verified.")
                        st.rerun()
                with ac2:
                    st.caption("Marking as verified means you've confirmed this fact "
                               "from another source.")

    queue_items = get_verifications_for_article(article_id)
    pending_q = [q for q in queue_items if q.get("status") == "pending"]
    resolved_q = [q for q in queue_items if q.get("status") == "resolved"]
    if pending_q or resolved_q:
        st.divider()
        st.caption(f"Verification queue: {len(pending_q)} pending · {len(resolved_q)} resolved")


# ────────────────────────────────────────────────────────────────────────────
# Article card (lean, lazy)
# ────────────────────────────────────────────────────────────────────────────
def _render_article_card(article, run_id=""):
    article_id = article.get("id")
    title = article.get("title", "Untitled")
    atype = article.get("article_type", "spoke")
    status = article.get("status", "draft")
    wc = article.get("word_count") or 0
    type_emoji = {"hub": "🏛️", "spoke": "📄", "sub_spoke": "📃", "faq": "❓"}.get(atype, "📄")
    status_emoji = {"published": "🟢", "approved": "🟡", "draft": "⚪",
                    "rewriting": "🔄", "failed": "🔴"}.get(status, "⚪")

    label = f"{type_emoji} {title}  ·  {status_emoji} {status}  ·  {wc} words"

    with st.expander(label, expanded=False):
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Brand", f"{article.get('brand_score') or 0:.1f}/10")
        fs = article.get("fact_check_score") or article.get("fact_score")
        sourced = article.get("sourced_claims_count")
        total_checked = article.get("total_claims_checked")
        if fs is not None and sourced is not None and total_checked:
            fact_label = f"{fs:.0%} ({sourced}/{total_checked} sourced)"
        elif fs is not None:
            fact_label = f"{fs:.0%}"
        else:
            fact_label = "—"
        c2.metric("Facts sourced", fact_label)
        r = article.get("readability")
        c3.metric("Readability", f"{r:.0f}" if r is not None else "—")
        c4.metric("Iterations", article.get("iteration") or 0)

        # Build markdown lazily — only the bytes the user is about to download
        md_bytes = _build_markdown(article).encode("utf-8")
        slug = article.get("slug") or f"untitled-{(article_id or '')[:8]}"

        d1, d2, d3 = st.columns([1, 1, 1])
        with d1:
            st.download_button(
                "⬇️ Download .md",
                data=md_bytes,
                file_name=f"{slug}.md",
                mime="text/markdown",
                key=f"dl_md_{article_id}",
                use_container_width=True,
            )
            _art_id = article.get("id", "")
            if _art_id and run_id and run_id != "all":
                st.link_button(
                    "Open in Viewer →",
                    f"http://127.0.0.1:8000/output-viewer?run={run_id}&article={_art_id}",
                    use_container_width=True,
                )
        with d3:
            st.download_button(
                "⬇️ Download .json",
                data=json.dumps(article, indent=2, default=str).encode("utf-8"),
                file_name=f"{slug}.json",
                mime="application/json",
                key=f"dl_json_{article_id}",
                use_container_width=True,
            )

        t1, t2, t3, t4, t5 = st.tabs(["📄 Content", "🔁 Stages", "🏷️ Meta", "🔍 Fact Check", "📚 KB Facts"])

        with t1:
            content = article.get("content_md") or article.get("content") or ""
            if content.strip():
                st.markdown(content)
            else:
                st.info("No content yet.")

        with t2:
            # Stages are fetched only when this tab is rendered
            _render_stage_timeline(_fetch_stages(article_id))

        with t3:
            _render_meta_tab(article)

        with t4:
            _render_fact_check_tab(article)

        with t5:
            _render_kb_facts_tab(article_id)


# ────────────────────────────────────────────────────────────────────────────
# Bulk zip — built lazily, cached per filter set
# ────────────────────────────────────────────────────────────────────────────
def _build_cluster_zip(articles):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for a in articles:
            content = a.get("content_md") or a.get("content") or ""
            if not content.strip():
                continue
            slug = a.get("slug") or f"untitled-{(a.get('id') or '')[:8]}"
            zf.writestr(f"{slug}.md", _build_markdown(a))
        manifest = [{
            "id": a.get("id"), "slug": a.get("slug"), "title": a.get("title"),
            "type": a.get("article_type"), "status": a.get("status"),
            "word_count": a.get("word_count"), "brand_score": a.get("brand_score"),
            "fact_score": a.get("fact_score"),
        } for a in articles]
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    buf.seek(0)
    return buf.read()


# ────────────────────────────────────────────────────────────────────────────
# Main render
# ────────────────────────────────────────────────────────────────────────────
def render_output_viewer(monitor=None):
    st.markdown("### 📦 Article Output Viewer")
    st.caption("Browse, read, and download finished articles.")

    # Pause auto-refresh control — Streamlit's autorefresh is global, but if
    # we set a session flag the dashboard.py block can check it and skip rerun.
    pcol1, pcol2, pcol3 = st.columns([2, 1, 1])
    with pcol1:
        st.session_state["pause_autorefresh"] = st.checkbox(
            "⏸ Pause auto-refresh while reading",
            value=st.session_state.get("pause_autorefresh", True),
            key="ov_pause_autorefresh",
        )
    with pcol2:
        if st.button("🔄 Refresh data", key="ov_refresh", use_container_width=True):
            _fetch_runs.clear()
            _fetch_clusters_for_run.clear()
            _fetch_articles.clear()
            _fetch_stages.clear()
            st.rerun()
    with pcol3:
        st.caption(f"Cache TTL: 5s")

    # Filters
    runs = _fetch_runs()
    run_options = ["all"] + [r["id"] for r in runs]
    run_labels = {"all": "All runs"}
    for r in runs:
        ts = (r.get("created_at") or "")[:16]
        run_labels[r["id"]] = f"{r.get('topic','?')} · {ts}"

    f1, f2, f3, f4 = st.columns([3, 2, 2, 2])
    with f1:
        run_filter = st.selectbox(
            "Run", run_options,
            format_func=lambda x: run_labels.get(x, x),
            key="ov_run_filter",
        )
    with f2:
        clusters = _fetch_clusters_for_run(run_filter)
        cluster_options = ["all"] + [c["id"] for c in clusters]
        cluster_labels = {"all": "All clusters"}
        for c in clusters:
            cluster_labels[c["id"]] = c.get("topic") or c.get("name") or str(c.get("id"))[:12]
        cluster_filter = st.selectbox(
            "Cluster", cluster_options,
            format_func=lambda x: cluster_labels.get(x, x),
            key="ov_cluster_filter",
        )
    with f3:
        status_filter = st.selectbox(
            "Status", ["all", "draft", "rewriting", "approved", "published", "failed"],
            key="ov_status_filter",
        )
    with f4:
        type_filter = st.selectbox(
            "Type", ["all", "hub", "spoke", "sub_spoke", "faq"],
            key="ov_type_filter",
        )

    articles = _fetch_articles(cluster_filter, status_filter, type_filter)
    total = len(articles)
    written = sum(1 for a in articles if (a.get("content_md") or a.get("content") or "").strip())
    total_words = sum(a.get("word_count") or 0 for a in articles)

    # Summary bar
    s1, s2, s3, s4 = st.columns([1, 1, 1, 2])
    s1.metric("Articles", total)
    s2.metric("Written", written)
    s3.metric("Total words", f"{total_words:,}")
    with s4:
        # Lazy zip — only built when user clicks the button.
        # First click re-renders with `_show_zip=True` and builds + offers download.
        zip_state_key = f"zip_ready_{cluster_filter}_{status_filter}_{type_filter}"
        if not st.session_state.get(zip_state_key):
            if written > 0 and st.button("📦 Generate .zip", key="ov_gen_zip",
                                          use_container_width=True):
                st.session_state[zip_state_key] = _build_cluster_zip(articles)
                st.rerun()
        else:
            st.download_button(
                "⬇️ Download .zip",
                data=st.session_state[zip_state_key],
                file_name=f"articles_{datetime.now().strftime('%Y%m%d_%H%M')}.zip",
                mime="application/zip",
                key="ov_dl_zip",
                use_container_width=True,
            )

    st.divider()

    if not articles:
        st.info("No articles match these filters.")
        return

    # Pagination
    page_key = "ov_page"
    if page_key not in st.session_state:
        st.session_state[page_key] = 0
    n_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    if st.session_state[page_key] >= n_pages:
        st.session_state[page_key] = 0

    pc1, pc2, pc3 = st.columns([1, 3, 1])
    with pc1:
        if st.button("◀ Prev", disabled=(st.session_state[page_key] == 0),
                      use_container_width=True):
            st.session_state[page_key] -= 1
            st.rerun()
    with pc2:
        st.caption(f"Page {st.session_state[page_key] + 1} of {n_pages}  ·  "
                   f"showing articles {st.session_state[page_key]*PAGE_SIZE + 1}–"
                   f"{min((st.session_state[page_key]+1)*PAGE_SIZE, total)}")
    with pc3:
        if st.button("Next ▶", disabled=(st.session_state[page_key] >= n_pages - 1),
                      use_container_width=True):
            st.session_state[page_key] += 1
            st.rerun()

    start = st.session_state[page_key] * PAGE_SIZE
    end = start + PAGE_SIZE
    for article in articles[start:end]:
        _render_article_card(article, run_id=run_filter)