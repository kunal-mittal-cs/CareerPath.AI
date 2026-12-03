"""Deterministic tools available to CareerPath's LangGraph agents."""

def extract_resume_profile(resume_text: str) -> dict:
    from app.services.resume_analyzer import _detect_skills
    import re
    text=resume_text or ''
    sections={name:bool(re.search(pattern,text,re.I)) for name,pattern in {
        'projects':r'\bprojects?\b','experience':r'\b(experience|internship|employment)\b',
        'education':r'\b(education|university|college|bachelor|b\.tech)\b',
        'certifications':r'\b(certifications?|certificates?)\b'}.items()}
    return {'skills':_detect_skills(text),'sections':sections,'word_count':len(text.split())}

def extract_job_requirements(jd_text: str) -> dict:
    from app.services.resume_analyzer import _detect_skills
    import re
    text=jd_text or ''; skills=_detect_skills(text)
    required=[]; preferred=[]
    for skill in skills:
        sentences=[s for s in re.split(r'[\n.;!?]+',text) if skill.casefold() in s.casefold()]
        joined=' '.join(sentences).casefold()
        (required if any(k in joined for k in ['must have','required','mandatory','essential']) else preferred if any(k in joined for k in ['preferred','nice to have','bonus','desirable']) else required).append(skill)
    return {'skills':skills,'required_skills':required,'preferred_skills':preferred}

def create_skill_gap_plan(analysis: dict) -> list[dict]:
    gaps=analysis.get('missing_skills') or analysis.get('skill_gaps') or []
    return [{'skill':g.get('skill') if isinstance(g,dict) else str(g), 'priority':'high' if i<3 else 'medium', 'action':f"Build or document truthful hands-on evidence for {g.get('skill') if isinstance(g,dict) else g}; add a small project or practical exercise."} for i,g in enumerate(gaps[:10])]

def create_strength_plan(analysis: dict) -> list[str]:
    return ['Keep the strongest matching projects and measurable outcomes near the top of the resume.','Prepare concise STAR stories for the skills already evidenced in the resume.','Tailor the professional summary to this role without adding unsupported claims.']

def jobsforce_search_tool(params: dict) -> list[dict]:
    """Read-only live search against JobsForce India's public API."""
    import httpx
    from app.config import JOBS_API_TIMEOUT_SECONDS
    with httpx.Client(timeout=JOBS_API_TIMEOUT_SECONDS,follow_redirects=True,headers={'User-Agent':'careerpath.ai/1.0'}) as client:
        response=client.get('https://jobsforceindia.com/api/public/v1/jobs',params=params)
        response.raise_for_status(); payload=response.json()
    rows=payload.get('results',[]) if isinstance(payload,dict) else payload
    output=[]
    for x in rows or []:
        hiring=x.get('hiring') or {}; company=hiring.get('display') or hiring.get('name') or 'Company not listed'
        loc=x.get('location') or {}; location=', '.join(v for v in [loc.get('city'),loc.get('state'),loc.get('country')] if v) if isinstance(loc,dict) else str(loc)
        salary=x.get('salary') or {}; salary_text=salary.get('label','') if isinstance(salary,dict) else str(salary or '')
        url=x.get('url'); apply_url=x.get('apply_url') or url
        if url and not url.startswith('http'): url='https://jobsforceindia.com'+url
        if apply_url and not apply_url.startswith('http'): apply_url='https://jobsforceindia.com'+apply_url
        output.append({'title':x.get('title') or 'Role not specified','company':company,'location':location or 'India','url':url,'apply_url':apply_url,'description':x.get('summary') or '', 'salary':salary_text,'source':'JobsForce India','job_id':str(x.get('id','')),'work_mode':x.get('work_mode') or 'Not specified','experience':(x.get('experience') or {}).get('label') or 'Not specified'})
    return output

def rank_job_results_tool(rows: list[dict], resume_text: str = '', work_mode: str = '') -> list[dict]:
    from app.services.resume_analyzer import rule_based_analysis
    ranked=[]
    for item in rows:
        if work_mode=='hybrid' and item.get('work_mode','').casefold()!='hybrid': continue
        if resume_text:
            fit=rule_based_analysis(resume_text,item.get('title','')+' '+item.get('description',''))
            item['resume_fit']=fit['match_score']; item['matched_skills']=fit['matched_skills'][:5]
        ranked.append(item)
    ranked.sort(key=lambda x:x.get('resume_fit',0),reverse=True)
    return ranked
