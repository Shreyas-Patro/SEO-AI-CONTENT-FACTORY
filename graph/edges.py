"""
graph/edges.py — conditional edges (the supervisor's decisions).

These functions return the NAME of the next node to run.
"""
from typing import Dict, Any
from config_loader import cfg


def supervisor_after_advance(graph_state: Dict[str, Any]) -> str:
    """If the queue still has items, loop. Otherwise end."""
    if graph_state.get("current_article_id"):
        return "lead_writer"
    return "END"


def gate_check(graph_state: Dict[str, Any]) -> str:
    """After Layer 1, halt for human approval. Resume only if approved."""
    if graph_state.get("gate_status") == "approved":
        return "content_architect"
    return "WAIT"