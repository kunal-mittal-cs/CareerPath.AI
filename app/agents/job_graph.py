"""Compatibility entry point for the unified job-discovery LangGraph workflow."""
from app.agents.orchestrator import orchestrator, LANGGRAPH_AVAILABLE


def run_job_graph(query: str, location: str, resume_text: str = ""):
    if not LANGGRAPH_AVAILABLE:
        raise RuntimeError("LangGraph is required. Install requirements.txt and restart.")
    params = {"q": query or "fresher internship", "per_page": 20, "page": 1}
    if location and location.casefold() not in {"remote", "anywhere"}:
        params["city"] = location
    return orchestrator.run_job_search_graph(params, resume_text or "", "")


# Graph compilation is performed by the shared orchestrator for each invocation.
job_graph = None
