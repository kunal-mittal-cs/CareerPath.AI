"""CareerPath Evidence Engine: transparent local resume/JD fit assessment."""
import re
from app.services.resume_analyzer import _text, _detect_skills, _ats_checks, _build_result, _contains

STOP=set("the and for with from that this will are you your our their have has had not but all any can may who what when where how why into onto over under per via using use used work working role job team ability skills skill experience years year required preferred must should including such etc about more least plus strong good excellent knowledge proficient familiar responsible responsibilities candidate applicant position opportunity join company business within across also than then both each other while through provide support ensure demonstrated proven related relevant".split())
SYNONYMS={"analyse":"analyze","analysing":"analyze","analysis":"analyze","visualisation":"visualization","visualise":"visualize","modelling":"modeling","optimisation":"optimization","stakeholders":"stakeholder","dashboards":"dashboard","reports":"report","insights":"insight","developed":"develop","building":"build","built":"build","created":"create","implemented":"implement","managed":"manage","led":"lead","collaborated":"collaborate","communicated":"communicate","automated":"automate","improved":"improve","reduced":"reduce","increased":"increase","designed":"design","delivered":"deliver","conducted":"conduct","performed":"perform","maintained":"maintain"}

def tokens(text):
    return [SYNONYMS.get(w,w) for w in re.findall(r"[a-zA-Z][a-zA-Z0-9+#.-]{1,}",(text or "").casefold()) if w not in STOP and len(w)>1]

def similarity(resume,jd):
    jt=tokens(jd); rt=set(tokens(resume))
    if not jt or not rt:return 0,[]
    freq={}
    for w in jt:freq[w]=freq.get(w,0)+1
    weights={w:1+min(1,(n-1)*.25) for w,n in freq.items()}
    found=[w for w in freq if w in rt]
    lexical=100*sum(weights[w] for w in found)/sum(weights.values())
    # Lightweight local ML signal: TF-IDF cosine similarity, trained on each
    # resume/JD pair at inference time. No hosted API, model download or card.
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        matrix=TfidfVectorizer(ngram_range=(1,2),sublinear_tf=True,stop_words='english').fit_transform([resume,jd])
        tfidf=float(cosine_similarity(matrix[0:1],matrix[1:2])[0][0])*100
        score=round(.65*lexical+.35*tfidf)
    except Exception:
        score=round(lexical)
    return score,found[:20]

def dimension(label,score,weight,detail):
    score=max(0,min(100,int(score)))
    return {"label":label,"score":score,"weight":weight,"weighted_points":round(score*weight/100,1),"detail":detail}

def analyze_match(resume,jd):
    resume=_text(resume); jd=_text(jd)
    rs=_detect_skills(resume); js=_detect_skills(jd); rset={x.casefold() for x in rs}
    skill_weights={}
    for skill in js:
        segments=re.split(r"[\n.;!?]+",jd.casefold())
        ctx=" ".join(segment for segment in segments if skill.casefold() in segment)
        skill_weights[skill]=1.5 if re.search(r"\b(must have|required|mandatory|essential)\b",ctx) else .7 if re.search(r"\b(preferred|nice to have|bonus|desirable)\b",ctx) else 1.0
    matched=[x for x in js if x.casefold() in rset]; gaps=[x for x in js if x.casefold() not in rset]
    total=sum(skill_weights.values()); skill_score=round(100*sum(skill_weights[x] for x in matched)/total) if total else 0
    context_score,context_terms=similarity(resume,jd)
    chunks=[re.sub(r"\s+"," ",x).strip(" -•▪●") for x in re.split(r"\n+|(?<=[.!?])\s+|[•▪●]",resume) if len(x.strip())>=18]
    actions={"built","developed","implemented","created","designed","analyzed","analysed","automated","led","managed","delivered","improved","reduced","increased","deployed","integrated","optimized","optimised","conducted","presented","launched"}
    action_chunks=[c for c in chunks if set(tokens(c)) & actions]
    quantified=[c for c in chunks if re.search(r"\b\d+(?:\.\d+)?%|\b\d+\s*(?:users|customers|clients|records|rows|hours|days|projects|reports|queries)\b|[$₹]\s?\d",c,re.I)]
    section_signal=bool(re.search(r"\b(projects?|experience|internships?|employment|work history|professional experience)\b",resume,re.I))
    evidence_score=min(100,len(action_chunks)*18+len(quantified)*22+(18 if section_signal else 0)); evidence_score=max(15 if chunks else 0,evidence_score)
    role_chunks=[c for c in chunks if re.search(r"\b(project|experience|internship|develop|built|implemented|analy|managed|led|designed|automated)\b",c,re.I)]
    if role_chunks:
        local=[similarity(c," ".join(tokens(jd)))[0] for c in role_chunks]
        relevance=round(.65*sum(local)/len(local)+.35*context_score)
    else: relevance=round(context_score*.65)
    jl=jd.casefold(); rl=resume.casefold()
    degree_req=bool(re.search(r"\b(bachelor|b\.?tech|b\.?e\.?|b\.?sc|bca|bba|bcom|undergraduate|degree)\b",jl))
    masters_req=bool(re.search(r"\b(master|m\.?tech|m\.?sc|mba|postgraduate|ph\.?d)\b",jl))
    undergrad=bool(re.search(r"\b(bachelor|b\.?tech|b\.?e\.?|b\.?sc|bca|bba|bcom|undergraduate)\b",rl))
    masters=bool(re.search(r"\b(master|m\.?tech|m\.?sc|mba|postgraduate|ph\.?d)\b",rl))
    qsignals=[]
    if degree_req:qsignals.append(undergrad or masters)
    if masters_req:qsignals.append(masters)
    yrs=re.search(r"\b(\d+)\+?\s*(?:years|yrs)\b",jl)
    if yrs:
        y=int(yrs.group(1)); ry=[int(x) for x in re.findall(r"\b(\d+)\+?\s*(?:years|yrs)\b",rl)]; qsignals.append(bool(ry and max(ry)>=y))
    if qsignals: qual=round(100*sum(qsignals)/len(qsignals)); qdetail=f"{sum(qsignals)} of {len(qsignals)} explicit qualification/experience signals found; common degree abbreviations are recognised."
    else: qual=70 if re.search(r"\b(education|bachelor|btech|degree|university|college)\b",rl) else 35; qdetail="No explicit qualification requirement was found in the JD; this low-weight dimension is treated as neutral."
    checks=_ats_checks(resume); ats=round(100*sum(bool(c["passed"]) for c in checks)/max(1,len(checks)))
    dims=[dimension("Skill alignment",skill_score,35,f"Weighted overlap across {len(js)} recognised role skills; mandatory requirements receive higher weight."),dimension("Role-context similarity",relevance,25,f"Synonym-normalised context comparison; {len(context_terms)} meaningful JD terms overlap."),dimension("Evidence strength",evidence_score,20,f"Detected {len(action_chunks)} action-oriented statements and {len(quantified)} quantified statements."),dimension("Qualification alignment",qual,10,qdetail),dimension("Resume structure signals",ats,10,f"{sum(bool(c['passed']) for c in checks)} of {len(checks)} extracted-text checks passed.")]
    score=round(sum(d["weighted_points"] for d in dims))
    evidence=[]
    for skill in matched:
        excerpt=next((c[:240] for c in chunks if _contains(c,skill)),"Skill detected in extracted resume text.")
        evidence.append({"skill":skill,"status":"matched","weight":skill_weights[skill],"excerpt":excerpt})
    for skill in gaps:evidence.append({"skill":skill,"status":"not_evidenced","weight":skill_weights[skill],"excerpt":"Not found in extracted resume text. Add evidence only if this reflects your actual experience."})
    conf=min(95,25+min(25,len(resume)//120)+min(25,len(jd)//100)+min(20,len(js)*2)); reasons=[]
    if len(resume)<500:reasons.append("Resume text is short; extraction may be incomplete.")
    if len(js)<3:reasons.append("Fewer than three recognised skills were extracted from the JD.")
    if len(resume)>=500 and len(js)>=3:reasons.append("Both documents contain sufficient extracted text for a structured estimate.")
    confidence={"score":conf,"level":"high" if conf>=75 else "medium" if conf>=50 else "low","reasons":reasons}
    strengths=[]
    if matched:strengths.append("Evidence of these role skills appears in the resume: "+", ".join(matched[:6])+".")
    if quantified:strengths.append(f"The resume includes {len(quantified)} quantified achievement or scope statement(s).")
    if action_chunks:strengths.append(f"The resume contains {len(action_chunks)} action-oriented project or experience statement(s).")
    weaknesses=[]
    if gaps:weaknesses.append("These JD skills were not clearly evidenced: "+", ".join(gaps[:7])+".")
    if not quantified:weaknesses.append("Few measurable outcomes were detected; add truthful scope or results where available.")
    if relevance<45:weaknesses.append("Project and experience descriptions have limited overlap with this role's responsibilities.")
    rec=[]
    if gaps:rec.append("Prioritise high-weight missing skills and add a project example only where you genuinely have evidence.")
    if not quantified:rec.append("Rewrite selected bullets to show action, scope and outcome; do not invent metrics.")
    if relevance<55:rec.append("Move the most role-relevant projects and responsibilities higher in the resume.")
    if ats<80:rec.append("Review contact details and standard section headings in the source document.")
    if not rec:rec.append("Keep the strongest role-relevant evidence near the top and tailor the summary to this opportunity.")
    overall="The resume shows a useful evidence base for this role; review the dimension breakdown and address the highest-priority gaps." if score>=70 else "There is partial alignment with this role. Strengthen the evidence for priority requirements before applying." if score>=45 else "The current resume provides limited evidence for this role. Review the missing requirements and consider adjacent roles while building relevant proof."
    return _build_result(score=score,strengths=strengths or ["The extracted resume does not yet provide enough evidence to identify a clear strength."],weaknesses=weaknesses,skill_gaps=gaps,matched_skills=matched,required_skills=js,recommendations=rec,ats_checks=checks,overall_recommendation=overall,analysis_type="evidence_engine",analysis_note="Deterministic multi-dimensional assessment (skills, role-context similarity, evidence strength, qualifications and extracted-text structure). AI is not used to calculate this score. This is a decision-support estimate, not an ATS ranking or hiring probability.",score_dimensions=dims,confidence=confidence,evidence=evidence,scoring_method="weighted_evidence_v1")
