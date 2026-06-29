"""
graph/single_article_nodes.py

Node functions specific to the focused single-article pipeline.
Only node_outline_generator lives here — all other nodes are imported
directly from graph.nodes (faq_architect, research_prompt etc.) unchanged.
"""
from typing import Dict, Any

from db.artifacts import increment_run_counters, update_pipeline_run
from db.pipeline_state import PipelineState, StateKeys


def node_outline_generator(graph_state: Dict[str, Any]) -> Dict[str, Any]:
    from agents.outline_generator import OutlineGeneratorAgent

    run_id = graph_state["run_id"]
    tenant_id = graph_state.get("tenant_id", "alldoors")
    title = graph_state.get("focused_title") or graph_state.get("topic", "")
    brief = graph_state.get("focused_brief", "") or ""

    update_pipeline_run(run_id, current_stage="focused_l2_outline")

    agent = OutlineGeneratorAgent(run_id, tenant_id=tenant_id)
    result = agent.run({"title": title, "brief": brief, "topic": title})

    cluster_id = result.get("cluster_id")
    update_pipeline_run(run_id, cluster_id=cluster_id)

    state = PipelineState.load(run_id)
    state.set(StateKeys.CLUSTER_ID, cluster_id)

    increment_run_counters(run_id, cost=agent.cost_usd, llm_calls=agent.llm_calls)

    return {
        "cluster_id": cluster_id,
        "current_stage": "focused_l2_faq",
        "total_cost_usd": graph_state.get("total_cost_usd", 0) + agent.cost_usd,
        "total_llm_calls": graph_state.get("total_llm_calls", 0) + agent.llm_calls,
    }
