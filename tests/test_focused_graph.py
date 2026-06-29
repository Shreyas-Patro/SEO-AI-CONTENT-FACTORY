import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_build_focused_l2_graph_imports():
    """Graph must compile without error (no API calls made at build time)."""
    from graph.single_article_pipeline import build_focused_l2_graph
    graph = build_focused_l2_graph()
    assert graph is not None

def test_node_outline_generator_exists():
    from graph.single_article_nodes import node_outline_generator
    assert callable(node_outline_generator)

def test_focused_l2_graph_has_correct_nodes():
    from graph.single_article_pipeline import build_focused_l2_graph
    from langgraph.graph import StateGraph
    # Build and inspect the graph's node names
    graph = build_focused_l2_graph()
    # LangGraph compiled graphs expose get_graph() for inspection
    g = graph.get_graph()
    node_names = list(g.nodes.keys())
    assert "outline_generator" in node_names
    assert "faq_architect" in node_names
    assert "research_prompt" in node_names

def test_existing_pipeline_untouched():
    """build_layer1_graph and build_layer3_graph must still compile."""
    from graph.pipeline import build_layer1_graph, build_layer3_graph
    assert build_layer1_graph() is not None
    assert build_layer3_graph() is not None
