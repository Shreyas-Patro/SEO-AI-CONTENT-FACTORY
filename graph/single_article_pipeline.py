"""
graph/single_article_pipeline.py

Focused single-article L2 graph.
L1 reuses build_layer1_graph() from graph.pipeline unchanged.
L3 reuses build_layer3_graph() from graph.pipeline unchanged.
Only L2 is different: outline_generator replaces content_architect.
"""
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from graph.state import PipelineGraphState
from graph.nodes import node_faq_architect, node_research_prompt
from graph.single_article_nodes import node_outline_generator


def build_focused_l2_graph():
    """
    Focused L2: outline_generator → faq_architect → research_prompt.
    Creates a cluster-of-1 article then hands off to existing faq + research agents.
    """
    g = StateGraph(PipelineGraphState)

    g.add_node("outline_generator", node_outline_generator)
    g.add_node("faq_architect", node_faq_architect)
    g.add_node("research_prompt", node_research_prompt)

    g.set_entry_point("outline_generator")
    g.add_edge("outline_generator", "faq_architect")
    g.add_edge("faq_architect", "research_prompt")
    g.add_edge("research_prompt", END)

    return g.compile(checkpointer=MemorySaver())
