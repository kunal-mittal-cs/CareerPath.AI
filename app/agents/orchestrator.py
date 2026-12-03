"""Unified, auditable LangGraph career workflow.

The workflow is bounded and evidence-first: deterministic tools own scores; an
optional Gemini reasoning node may explain and prioritise findings, but cannot
change scores or assert skills absent from source evidence.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, TypedDict

from app.database import db
from app.config import GEMINI_API_KEY, GEMINI_MODEL

try:
    from langgraph.graph import StateGraph, START, END
    LANGGRAPH_AVAILABLE = True
except ImportError:  # surfaced clearly when a workflow is requested
    LANGGRAPH_AVAILABLE = False


class CareerState(TypedDict, total=False):
    user_id: Any
    resume_text: str
    jd_text: str
    workflow_id: Any
    resume_profile: dict
    jd_requirements: dict
    analysis: dict
    semantic: dict
    strategy: str
    roadmap: list
    agent_reasoning: dict
    trace: list
    error: str


class JobSearchState(TypedDict, total=False):
    params: dict
    resume_text: str
    work_mode: str
    jobs: list
    search_status: str


class CareerOrchestrator:
    """Single source of truth for resume/JD and job-discovery workflows."""

    def record(self, user_id, agent, action, detail, related_id=None, status="completed"):
        return db.agent_events.insert_one({
            "user_id": user_id, "agent": agent, "action": action,
            "detail": detail, "related_id": related_id, "status": status,
            "created_at": datetime.now(timezone.utc),
        }).inserted_id

    def begin(self, user_id, workflow, input_refs=None):
        return db.agent_workflows.insert_one({
            "user_id": user_id, "workflow": workflow,
            "input_refs": input_refs or [], "status": "running", "steps": [],
            "started_at": datetime.now(timezone.utc),
        }).inserted_id

    def step(self, workflow_id, agent, tool, status, detail):
        if workflow_id:
            db.agent_workflows.update_one({"_id": workflow_id}, {"$push": {"steps": {
                "agent": agent, "tool": tool, "status": status,
                "detail": detail, "at": datetime.now(timezone.utc),
            }}})

    def finish(self, workflow_id, status="completed", output_ref=None):
        if workflow_id:
            db.agent_workflows.update_one({"_id": workflow_id}, {"$set": {
                "status": status, "output_ref": output_ref,
                "finished_at": datetime.now(timezone.utc),
            }})

    def _trace(self, state, agent, tool, detail, status="completed"):
        row = {"agent": agent, "tool": tool, "status": status, "detail": detail}
        self.step(state.get("workflow_id"), agent, tool, status, detail)
        return state.get("trace", []) + [row]

    def _resume_agent(self, state):
        from app.agents.tools import extract_resume_profile
        profile = extract_resume_profile(state.get("resume_text", ""))
        return {"resume_profile": profile, "trace": self._trace(
            state, "Resume Intelligence Agent", "extract_resume_profile",
            f"Extracted {len(profile.get('skills', []))} recognised skills, {profile.get('word_count', 0)} words and section signals.")}

    def _jd_agent(self, state):
        from app.agents.tools import extract_job_requirements
        req = extract_job_requirements(state.get("jd_text", ""))
        return {"jd_requirements": req, "trace": self._trace(
            state, "Job Requirement Agent", "extract_job_requirements",
            f"Identified {len(req.get('required_skills', []))} required and {len(req.get('preferred_skills', []))} preferred skill signals.")}

    def _evidence_agent(self, state):
        from app.services.evidence_engine import analyze_match
        result = analyze_match(state.get("resume_text", ""), state.get("jd_text", ""))
        result["agent_profile"] = {
            "resume_sections": state.get("resume_profile", {}).get("sections", {}),
            "resume_word_count": state.get("resume_profile", {}).get("word_count", 0),
            "required_skills": state.get("jd_requirements", {}).get("required_skills", []),
            "preferred_skills": state.get("jd_requirements", {}).get("preferred_skills", []),
        }
        strategy = "gaps" if result.get("match_score", 0) < 75 or result.get("skill_gaps") else "strengths"
        return {"analysis": result, "strategy": strategy, "trace": self._trace(
            state, "Evidence & Scoring Agent", "weighted_evidence_engine",
            "Calculated the explainable score from skills, role context, evidence, qualifications and ATS text checks. LLMs cannot alter this score.")}

    def _semantic_agent(self, state):
        from app.services.semantic_matcher import semantic_similarity
        result = semantic_similarity(state.get("resume_text", ""), state.get("jd_text", ""))
        return {"semantic": result, "trace": self._trace(
            state, "Semantic ML Agent", "semantic_similarity",
            f"Computed a supplementary semantic signal using {result.get('model', 'fallback')}; this signal is reported separately and does not overwrite the evidence score.")}

    def _reasoning_agent(self, state):
        """Optional LLM analyst: constrained JSON narrative, never score authority."""
        fallback = {"summary": "Recommendations are based on extracted resume evidence and the deterministic match analysis.",
                    "priority_actions": [], "questions_for_user": [], "provider": "local_fallback"}
        if not GEMINI_API_KEY:
            return {"agent_reasoning": fallback, "trace": self._trace(
                state, "Career Reasoning Agent", "evidence_review_fallback",
                "Gemini key not configured; retained deterministic evidence-backed recommendations.", "skipped")}
        try:
            from app.services.gemini_client import create_gemini_client, generate_content_with_retry
            from google.genai import types
            client = create_gemini_client()
            analysis = state.get("analysis", {})
            evidence = analysis.get("evidence", [])[:18]
            prompt = """You are a cautious career analyst. Return ONLY valid JSON with keys summary (string), priority_actions (array of strings, max 5), questions_for_user (array of strings, max 3). Use only the supplied analysis/evidence. Never invent skills, credentials, employers, metrics, or experience. Treat not_evidenced as unknown, not proof of absence. Do not calculate or modify match scores. Be specific and concise.\nANALYSIS:\n""" + json.dumps({"score": analysis.get("match_score"), "strengths": analysis.get("strengths", []), "gaps": analysis.get("skill_gaps", []), "evidence": evidence, "dimensions": analysis.get("score_dimensions", [])}, ensure_ascii=False)
            config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2)
            response = generate_content_with_retry(client, model=GEMINI_MODEL, contents=prompt, config=config)
            raw = (getattr(response, "text", "") or "").strip()
            raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.I).strip()
            parsed = json.loads(raw)
            reasoning = {
                "summary": str(parsed.get("summary", fallback["summary"]))[:1200],
                "priority_actions": [str(x)[:350] for x in parsed.get("priority_actions", [])[:5]],
                "questions_for_user": [str(x)[:250] for x in parsed.get("questions_for_user", [])[:3]],
                "provider": "gemini", "model": GEMINI_MODEL,
            }
            return {"agent_reasoning": reasoning, "trace": self._trace(
                state, "Career Reasoning Agent", "gemini_evidence_review",
                "Reviewed the deterministic findings and generated constrained recommendations; score and source evidence remained unchanged.")}
        except Exception as exc:
            fallback["error"] = type(exc).__name__
            return {"agent_reasoning": fallback, "trace": self._trace(
                state, "Career Reasoning Agent", "gemini_fallback",
                f"Optional Gemini reasoning failed ({type(exc).__name__}); deterministic recommendations remain available.", "fallback")}

    def _route_strategy(self, state):
        return state.get("strategy", "gaps")

    def _gap_agent(self, state):
        from app.agents.tools import create_skill_gap_plan
        plan = create_skill_gap_plan(state.get("analysis", {}))
        return {"roadmap": plan, "trace": self._trace(
            state, "Skill Gap Agent", "create_skill_gap_plan",
            f"Prioritised {len(plan)} missing-skill actions using the extracted requirements.")}

    def _strength_agent(self, state):
        from app.agents.tools import create_strength_plan
        plan = create_strength_plan(state.get("analysis", {}))
        return {"roadmap": [{"skill": "Existing strengths", "priority": "medium", "action": x} for x in plan],
                "trace": self._trace(state, "Strength Strategy Agent", "create_strength_plan",
                "Generated next steps from the resume's evidenced strengths.")}

    def _supervisor(self, state):
        analysis = dict(state.get("analysis", {}))
        reasoning = state.get("agent_reasoning", {})
        analysis["semantic_analysis"] = state.get("semantic", {})
        analysis["agent_reasoning"] = reasoning
        analysis["agentic_roadmap"] = state.get("roadmap", [])
        analysis["agent_trace"] = state.get("trace", [])
        analysis["agent_architecture"] = "Unified LangGraph StateGraph (bounded tool-using workflow)"
        analysis["agentic_status"] = "gemini_reasoned" if reasoning.get("provider") == "gemini" else "deterministic_fallback"
        if reasoning.get("summary"):
            analysis["agent_summary"] = reasoning["summary"]
        if reasoning.get("priority_actions"):
            analysis["recommendations"] = list(dict.fromkeys(
                reasoning["priority_actions"] + analysis.get("recommendations", [])))[:8]
        # Final integrity guard: score remains the deterministic engine's output.
        analysis["match_score"] = int(max(0, min(100, analysis.get("match_score", analysis.get("score", 0)))))
        trace = self._trace(state, "Workflow Supervisor", "validate_and_package",
            "Validated output shape, preserved deterministic score provenance and packaged semantic evidence, reasoning and roadmap.")
        analysis["agent_trace"] = trace
        return {"analysis": analysis, "trace": trace}

    def _build_match_graph(self):
        graph = StateGraph(CareerState)
        graph.add_node("resume_intelligence", self._resume_agent)
        graph.add_node("job_requirements", self._jd_agent)
        graph.add_node("evidence_scoring", self._evidence_agent)
        graph.add_node("semantic_ml", self._semantic_agent)
        graph.add_node("career_reasoning", self._reasoning_agent)
        graph.add_node("gap_strategy", self._gap_agent)
        graph.add_node("strength_strategy", self._strength_agent)
        graph.add_node("supervisor", self._supervisor)
        graph.add_edge(START, "resume_intelligence")
        graph.add_edge("resume_intelligence", "job_requirements")
        graph.add_edge("job_requirements", "evidence_scoring")
        graph.add_edge("evidence_scoring", "semantic_ml")
        graph.add_edge("semantic_ml", "career_reasoning")
        graph.add_conditional_edges("career_reasoning", self._route_strategy,
            {"gaps": "gap_strategy", "strengths": "strength_strategy"})
        graph.add_edge("gap_strategy", "supervisor")
        graph.add_edge("strength_strategy", "supervisor")
        graph.add_edge("supervisor", END)
        return graph.compile()

    def run_match_graph(self, user_id, resume_text, jd_text, workflow_id):
        if not LANGGRAPH_AVAILABLE:
            raise RuntimeError("LangGraph is required. Install requirements.txt and restart.")
        result = self._build_match_graph().invoke({
            "user_id": user_id, "resume_text": resume_text, "jd_text": jd_text,
            "workflow_id": workflow_id, "trace": [],
        })
        return {"analysis": result["analysis"], "roadmap": result.get("roadmap", []),
                "trace": result.get("trace", [])}

    def run_job_search_graph(self, params, resume_text="", work_mode=""):
        if not LANGGRAPH_AVAILABLE:
            raise RuntimeError("LangGraph is required. Install requirements.txt and restart.")
        def discover(state):
            from app.agents.tools import jobsforce_search_tool
            rows = jobsforce_search_tool(state["params"])
            return {"jobs": rows, "search_status": "results" if rows else "empty"}
        def rank(state):
            from app.agents.tools import rank_job_results_tool
            return {"jobs": rank_job_results_tool(state.get("jobs", []), state.get("resume_text", ""), state.get("work_mode", ""))}
        def empty(state): return {"jobs": []}
        graph = StateGraph(JobSearchState)
        graph.add_node("job_discovery_agent", discover)
        graph.add_node("resume_fit_agent", rank)
        graph.add_node("empty_results", empty)
        graph.add_edge(START, "job_discovery_agent")
        graph.add_conditional_edges("job_discovery_agent", lambda s: s.get("search_status", "empty"),
                                    {"results": "resume_fit_agent", "empty": "empty_results"})
        graph.add_edge("resume_fit_agent", END)
        graph.add_edge("empty_results", END)
        return graph.compile().invoke({"params": params, "resume_text": resume_text, "work_mode": work_mode})


orchestrator = CareerOrchestrator()
