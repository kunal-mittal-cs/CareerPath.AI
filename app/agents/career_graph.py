"""Compatibility entry point for the unified CareerPath LangGraph workflow.

All resume/JD entry points now delegate to app.agents.orchestrator so there is
one matching implementation and one scoring provenance.
"""
from app.agents.orchestrator import orchestrator, LANGGRAPH_AVAILABLE


def run_career_graph(resume_text: str, jd_text: str, user_id=None, workflow_id=None):
    if not LANGGRAPH_AVAILABLE:
        raise RuntimeError("LangGraph is required. Install requirements.txt and restart.")
    result = orchestrator.run_match_graph(user_id, resume_text, jd_text, workflow_id)
    return result["analysis"]


# Kept for callers that previously imported this name. Invocation is delegated
# through run_career_graph; the unified graph is compiled per run with fresh state.
career_graph = None
