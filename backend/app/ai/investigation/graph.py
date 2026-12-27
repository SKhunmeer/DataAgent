"""Small per-request LangGraph with one bounded structured-output correction."""

from langgraph.graph import END, START, StateGraph

from app.ai.investigation.nodes import (
    correct_once,
    finalize,
    investigate,
    prepare_context,
    route_after_preparation,
    route_after_verification,
    verify_draft,
)
from app.ai.investigation.provider import InvestigationProvider
from app.ai.investigation.state import InvestigationState


def build_investigation_graph(provider: InvestigationProvider):
    async def model_node(state: InvestigationState) -> InvestigationState:
        return await investigate(state, provider)

    async def correction_node(state: InvestigationState) -> InvestigationState:
        return await correct_once(state, provider)

    graph = StateGraph(InvestigationState)
    graph.add_node("prepare_context", prepare_context)
    graph.add_node("investigate", model_node)
    graph.add_node("verify_evidence", verify_draft)
    graph.add_node("correct_once", correction_node)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "prepare_context")
    graph.add_conditional_edges(
        "prepare_context",
        route_after_preparation,
        {"investigate": "investigate", "finalize": "finalize"},
    )
    graph.add_edge("investigate", "verify_evidence")
    graph.add_conditional_edges(
        "verify_evidence",
        route_after_verification,
        {"correct": "correct_once", "finalize": "finalize"},
    )
    graph.add_edge("correct_once", "verify_evidence")
    graph.add_edge("finalize", END)
    return graph.compile()
