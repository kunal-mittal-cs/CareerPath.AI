from __future__ import annotations
import os, re, uuid, logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from bson import ObjectId
from fastapi import APIRouter, Request, UploadFile, File, Form
from fastapi.responses import RedirectResponse, HTMLResponse, StreamingResponse, FileResponse
from fastapi.templating import Jinja2Templates
from docx import Document
from io import BytesIO
import httpx
from app.database import db
from app.services.resume_parser import extract_text
from app.services.resume_document import sanitize_resume_content
from app.services.resume_export import render_docx, render_pdf
from app.services.storage_paths import resolve_storage_path
from app.services.object_storage import put_object, get_object, delete_object
from app.services.gemini_client import create_gemini_client, generate_content_with_retry
from app.config import LOCAL_STORAGE_DIR, MAX_UPLOAD_MB, GEMINI_API_KEY, GEMINI_MODEL
from app.services.resume_analyzer import analyze_resume, rule_based_analysis
from app.agents.orchestrator import orchestrator
from app.services.resume_analyzer import _detect_skills

router = APIRouter()
templates = Jinja2Templates(directory='app/templates')
log = logging.getLogger(__name__)
STORE = Path(LOCAL_STORAGE_DIR) / 'library'; STORE.mkdir(parents=True, exist_ok=True)
ALLOWED = {'.pdf', '.docx'}


def current_user(request):
    raw = request.session.get('user_id')
    if not raw: return None
    try: return db.users.find_one({'_id': ObjectId(raw)})
    except Exception: return None

def oid(value):
    try: return ObjectId(value)
    except Exception: return None

def page(request, name, user, **ctx):
    unread_count = db.career_notifications.count_documents({'user_id': user['_id'], 'read': False}) if user else 0
    return templates.TemplateResponse(request=request, name=name, context={'user':user, 'unread_count':unread_count, **ctx})

def safe_text(text): return re.sub(r'\s+', ' ', (text or '')).strip()

def event(user_id, agent, action, detail, status='completed', related_id=None):
    orchestrator.record(user_id, agent, action, detail, related_id=related_id, status=status)
    db.career_notifications.insert_one({'user_id': user_id, 'title': action, 'message': detail, 'category': agent, 'related_id': related_id, 'read': False, 'created_at': datetime.now(timezone.utc)})

def login_required(request):
    user=current_user(request)
    return user

@router.get('/dashboard')
def dashboard(request: Request):
    user=login_required(request)
    if not user: return RedirectResponse('/login',303)
    uid=user['_id']
    counts={
      'resumes':db.career_files.count_documents({'user_id':uid,'kind':'resume'}),
      'jobs':db.career_jobs.count_documents({'user_id':uid}),
      'applications':db.career_applications.count_documents({'user_id':uid}),
      'analyses':db.career_analyses.count_documents({'user_id':uid}),
      'interviews':db.attempts.count_documents({'user_id':uid,'interview':{'$exists':True}}),
      'completed_interviews':db.attempts.count_documents({'user_id':uid,'interview.status':'completed'}),
      'roadmap_tasks':db.career_roadmap.count_documents({'user_id':uid}),
      'completed_roadmap_tasks':db.career_roadmap.count_documents({'user_id':uid,'status':'done'})}
    latest=db.career_analyses.find_one({'user_id':uid},sort=[('created_at',-1)])
    apps=list(db.career_applications.find({'user_id':uid}).sort('updated_at',-1).limit(5))
    for a in apps: a['_id']=str(a['_id'])
    recent_events=list(db.agent_events.find({'user_id':uid}).sort('created_at',-1).limit(5))
    for item in recent_events:
        item['_id']=str(item['_id'])
    return page(request,'workspace/dashboard.html',user,counts=counts,latest=latest,applications=apps,recent_events=recent_events)

@router.get('/library')
def library(request: Request):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    resumes=list(db.career_files.find({'user_id':user['_id'],'kind':'resume'}).sort('created_at',-1))
    jds=list(db.career_files.find({'user_id':user['_id'],'kind':'jd'}).sort('created_at',-1))
    return page(request,'workspace/library.html',user,resumes=resumes,jds=jds,error=None)

@router.post('/library/upload')
async def upload_library(request: Request, kind: str=Form(...), label: str=Form(''), file: UploadFile=File(None), jd_text: str=Form('')):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    if kind not in {'resume','jd'}: return RedirectResponse('/library',303)
    try:
        text=''; original=''
        if file and file.filename:
            ext=Path(file.filename).suffix.lower()
            if ext not in ALLOWED: raise ValueError('Use a PDF or DOCX file.')
            data=await file.read(MAX_UPLOAD_MB*1024*1024+1)
            if len(data)>MAX_UPLOAD_MB*1024*1024: raise ValueError(f'Maximum upload size is {MAX_UPLOAD_MB} MB.')
            text=extract_text(data,file.filename); original=Path(file.filename).name
            stored=f'library/{uuid.uuid4().hex}{ext}'; put_object(stored,data,'application/pdf' if ext=='.pdf' else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
        else:
            text=safe_text(jd_text)
            if kind=='resume': raise ValueError('Choose a PDF or DOCX resume.')
            if not text: raise ValueError('Paste a job description or upload a file.')
            original=label.strip() or 'Pasted job description'
            stored=None
        doc={'user_id':user['_id'],'kind':kind,'label':(label.strip() or original)[:120],'original_name':original,'storage_name':stored,'text':text,'is_default':False,'created_at':datetime.now(timezone.utc)}
        if kind=='resume' and db.career_files.count_documents({'user_id':user['_id'],'kind':'resume'})==0: doc['is_default']=True
        res=db.career_files.insert_one(doc)
        event(user['_id'],'Library Agent',f'Saved {kind}',f'{doc["label"]} is now available across your workspace.',related_id=str(res.inserted_id))
    except Exception as e:
        log.exception('Library upload failed')
        resumes=list(db.career_files.find({'user_id':user['_id'],'kind':'resume'}).sort('created_at',-1)); jds=list(db.career_files.find({'user_id':user['_id'],'kind':'jd'}).sort('created_at',-1))
        return page(request,'workspace/library.html',user,resumes=resumes,jds=jds,error=str(e))
    return RedirectResponse('/library',303)

@router.get('/library/{file_id}/download')
def download_library_file(request: Request, file_id: str):
    user=login_required(request); item=oid(file_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_files.find_one({'_id':item,'user_id':user['_id']}) if item else None
    if not doc or not doc.get('storage_name'):return RedirectResponse('/library',303)
    try: payload=get_object(doc['storage_name'])
    except Exception: return RedirectResponse('/library',303)
    from io import BytesIO
    return StreamingResponse(BytesIO(payload),media_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="{doc.get("original_name") or "resume"}"','Cache-Control':'private, no-store'})

@router.post('/library/{file_id}/default')
def set_default(request: Request,file_id:str):
    user=login_required(request); item=oid(file_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_files.find_one({'_id':item,'user_id':user['_id'],'kind':'resume'}) if item else None
    if doc:
        db.career_files.update_many({'user_id':user['_id'],'kind':'resume'},{'$set':{'is_default':False}})
        db.career_files.update_one({'_id':item},{'$set':{'is_default':True}})
    return RedirectResponse('/library',303)

@router.post('/library/{file_id}/delete')
def delete_library(request:Request,file_id:str):
    user=login_required(request); item=oid(file_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_files.find_one({'_id':item,'user_id':user['_id']}) if item else None
    if doc:
        if doc.get('storage_name'):
            try:delete_object(doc['storage_name'])
            except Exception:log.exception('Could not delete stored library object')
        db.career_files.delete_one({'_id':item,'user_id':user['_id']})
    return RedirectResponse('/library',303)

@router.get('/match')
def match_page(request:Request):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    resumes=list(db.career_files.find({'user_id':user['_id'],'kind':'resume'}).sort('created_at',-1)); jds=list(db.career_files.find({'user_id':user['_id'],'kind':'jd'}).sort('created_at',-1))
    return page(request,'workspace/match.html',user,resumes=resumes,jds=jds,error=None)

@router.post('/match')
def run_match(request:Request,resume_id:str=Form(...),jd_id:str=Form(...)):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    r,j=oid(resume_id),oid(jd_id)
    resume=db.career_files.find_one({'_id':r,'user_id':user['_id'],'kind':'resume'}) if r else None
    jd=db.career_files.find_one({'_id':j,'user_id':user['_id'],'kind':'jd'}) if j else None
    if not resume or not jd:return RedirectResponse('/match',303)
    workflow_id=orchestrator.begin(user['_id'],'resume_to_interview_prep',[str(r),str(j)])
    orchestrator.step(workflow_id,'Workspace Agent','load_private_resume_and_jd','completed',f'Loaded {resume["label"]} and {jd["label"]} from the private library.')
    graph_state=orchestrator.run_match_graph(user['_id'],resume['text'],jd['text'],workflow_id)
    result=graph_state['analysis']
    # Bridge into the existing timed assessment and recorded interview workflows.
    attempt_doc={'user_id':user['_id'],'created_at':datetime.now(timezone.utc),'status':'analysis_complete',
      'resume':{'filename':resume.get('original_name'),'storage_name':resume.get('storage_name'),'text':resume['text']},
      'job_description':{'filename':jd.get('original_name'),'storage_name':jd.get('storage_name'),'text':jd['text']},
      'analysis':result,'source':'careerpath_library','resume_id':r,'jd_id':j}
    attempt_id=db.attempts.insert_one(attempt_doc).inserted_id
    doc={'user_id':user['_id'],'resume_id':r,'jd_id':j,'resume_label':resume['label'],'jd_label':jd['label'],'analysis':result,'attempt_id':attempt_id,'workflow_id':workflow_id,'created_at':datetime.now(timezone.utc)}
    saved=db.career_analyses.insert_one(doc)
    event(user['_id'],'Match Agent','Resume–JD analysis',f'Compared {resume["label"]} with {jd["label"]}; generated an explainable skill and ATS review.',related_id=str(saved.inserted_id))
    # Seed roadmap from missing skills without duplicating open tasks.
    missing=result.get('missing_skills') or result.get('skill_gaps') or []
    for skill in missing[:12]:
        if isinstance(skill,dict): skill=skill.get('skill') or skill.get('name')
        if skill and not db.career_roadmap.find_one({'user_id':user['_id'],'skill':str(skill),'status':{'$ne':'done'}}):
            db.career_roadmap.insert_one({'user_id':user['_id'],'title':f'Build proficiency in {skill}','skill':str(skill),'source':'resume_match','status':'todo','priority':'high','created_at':datetime.now(timezone.utc)})
    orchestrator.step(workflow_id,'Roadmap Agent','create_skill_gap_tasks','completed',f'Converted {len(missing[:12])} detected skill gaps into trackable roadmap tasks.')
    orchestrator.finish(workflow_id,output_ref=str(saved.inserted_id))
    return RedirectResponse(f'/match/{saved.inserted_id}',303)

@router.get('/match/{analysis_id}')
def match_result(request:Request,analysis_id:str):
    user=login_required(request); item=oid(analysis_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_analyses.find_one({'_id':item,'user_id':user['_id']}) if item else None
    if not doc:return RedirectResponse('/match',303)
    return page(request,'workspace/match_result.html',user,doc=doc)

@router.get('/match/{analysis_id}/download')
def download_match_report(request: Request, analysis_id: str):
    """Generate a clean PDF from the authenticated user's saved match report."""
    user = login_required(request)
    item = oid(analysis_id)
    if not user:
        return RedirectResponse('/login', 303)
    doc = db.career_analyses.find_one({'_id': item, 'user_id': user['_id']}) if item else None
    if not doc:
        return RedirectResponse('/match', 303)
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether
    from xml.sax.saxutils import escape
    from io import BytesIO
    analysis = doc.get('analysis', {})
    buffer = BytesIO()
    pdf = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=17*mm, leftMargin=17*mm, topMargin=17*mm, bottomMargin=17*mm)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Brand', parent=styles['Title'], textColor=colors.HexColor('#244b3d'), fontSize=22, spaceAfter=5))
    styles.add(ParagraphStyle(name='SectionCP', parent=styles['Heading2'], textColor=colors.HexColor('#315c43'), spaceBefore=13, spaceAfter=6))
    styles.add(ParagraphStyle(name='SmallCP', parent=styles['BodyText'], fontSize=8.5, leading=12, textColor=colors.HexColor('#53645b')))
    story = [Paragraph('careerpath.ai', styles['Brand']), Paragraph('Resume–Job Description Analysis', styles['Heading2']),
             Paragraph(f"{escape(str(doc.get('resume_label','Resume')))}  ×  {escape(str(doc.get('jd_label','Target role')))}", styles['BodyText']), Spacer(1, 8)]
    score = int(analysis.get('match_score', analysis.get('score', 0)) or 0)
    story.append(Paragraph(f'<b>Estimated evidence match: {score}%</b>', styles['Heading1']))
    story.append(Paragraph(escape(str(analysis.get('overall_recommendation','Review the findings below.'))), styles['BodyText']))
    story.append(Paragraph('Score dimensions', styles['SectionCP']))
    rows = [['Dimension', 'Score', 'Weight', 'Contribution']]
    for d in analysis.get('score_dimensions', []):
        rows.append([str(d.get('label','')), f"{d.get('score',0)}/100", f"{d.get('weight',0)}%", str(d.get('weighted_points',0))])
    if len(rows) == 1: rows.append(['No dimension data', '—', '—', '—'])
    table = Table(rows, colWidths=[75*mm, 25*mm, 25*mm, 35*mm], repeatRows=1)
    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#244b3d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#dce6df')),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#f4f8f5')]),('PADDING',(0,0),(-1,-1),7)]))
    story.extend([table, Paragraph('Matched skills', styles['SectionCP']), Paragraph(escape(', '.join(analysis.get('matched_skills',[]) or ['No recognised matched skills.'])), styles['BodyText']),
                  Paragraph('Skills to review', styles['SectionCP']), Paragraph(escape(', '.join(analysis.get('skill_gaps',[]) or ['No identified skill gaps.'])), styles['BodyText']),
                  Paragraph('Strengths and recommendations', styles['SectionCP'])])
    for label, key in [('Strength', 'strengths'), ('Recommendation', 'recommendations')]:
        for value in (analysis.get(key) or [])[:8]: story.append(Paragraph(f'• {escape(str(value))}', styles['BodyText']))
    story.extend([Paragraph('Agent workflow', styles['SectionCP'])])
    for step in analysis.get('agent_trace', [])[:12]:
        story.append(Paragraph(f"<b>{escape(str(step.get('agent','Agent')))}</b> — {escape(str(step.get('detail','')))}", styles['SmallCP']))
        story.append(Spacer(1, 3))
    story.extend([Spacer(1, 8), Paragraph('This is a decision-support estimate based on extracted text and transparent scoring. It is not a hiring probability or guarantee. Review source documents and verify all evidence.', styles['SmallCP'])])
    pdf.build(story)
    buffer.seek(0)
    return StreamingResponse(buffer, media_type='application/pdf', headers={'Content-Disposition': 'attachment; filename="careerpath-match-report.pdf"'})


@router.get('/jobs')
def jobs_page(request:Request, q:str='', location:str='', work_mode:str='', experience:str='', min_salary:str=''):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    results=[]; provider='JobsForce India'; inferred_query=''; error=''
    default_resume=db.career_files.find_one({'user_id':user['_id'],'kind':'resume','is_default':True}) or db.career_files.find_one({'user_id':user['_id'],'kind':'resume'})
    if not q and default_resume: inferred_query=', '.join(_detect_skills(default_resume.get('text',''))[:4])
    effective_q=q or inferred_query or 'fresher internship'
    params={'q':effective_q,'per_page':20,'page':1}
    if location: params['city']=location
    if experience in {'entry','0-2','2-5'}: params['fresher']='true' if experience=='entry' else 'false'; params['experience_years']=0 if experience=='entry' else 1 if experience=='0-2' else 3
    if min_salary:
        try: params['min_monthly_pay']=max(0,int(float(min_salary)/12))
        except ValueError: pass
    if work_mode in {'remote','onsite'}: params['work_mode']=work_mode
    try:
        graph_state=orchestrator.run_job_search_graph(params,default_resume.get('text','') if default_resume else '',work_mode)
        results=graph_state.get('jobs',[])
    except Exception as exc:
        log.exception('JobsForce search unavailable'); error='JobsForce India could not be reached right now. Try again in a moment.'
    saved=list(db.career_jobs.find({'user_id':user['_id']}).sort('created_at',-1).limit(30))
    return page(request,'workspace/jobs.html',user,results=results,saved=saved,q=q,location=location,work_mode=work_mode,experience=experience,min_salary=min_salary,provider=provider,inferred_query=inferred_query,has_resume=bool(default_resume),error=error)

@router.post('/jobs/save')
def save_job(request:Request,title:str=Form(...),company:str=Form(''),location:str=Form(''),url:str=Form(''),description:str=Form(''),source:str=Form('Manual'),work_mode:str=Form('Not specified'),experience:str=Form('Not specified'),salary:str=Form('')):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    doc={'user_id':user['_id'],'title':title[:180],'company':company[:120],'location':location[:120],'url':url[:1000],'description':description[:20000],'source':source,'work_mode':work_mode,'experience':experience,'salary':salary,'created_at':datetime.now(timezone.utc)}
    res=db.career_jobs.insert_one(doc)
    event(user['_id'],'Job Agent','Saved opportunity',f'Saved {title} at {company or "an employer"}.',related_id=str(res.inserted_id))
    return RedirectResponse('/jobs',303)

@router.post('/jobs/apply-and-track')
def apply_and_track_job(request:Request,title:str=Form(...),company:str=Form(''),location:str=Form(''),job_url:str=Form(''),apply_url:str=Form(''),description:str=Form(''),source:str=Form('JobsForce')):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    from urllib.parse import urlparse
    target=(apply_url or job_url).strip()
    parsed=urlparse(target)
    if parsed.scheme not in {'http','https'} or not parsed.netloc:return RedirectResponse('/jobs',303)
    job={'user_id':user['_id'],'title':title[:180],'company':company[:120],'location':location[:120],'url':job_url[:1000],'description':description[:20000],'source':source[:80],'created_at':datetime.now(timezone.utc)}
    saved_job=db.career_jobs.insert_one(job)
    existing=db.career_applications.find_one({'user_id':user['_id'],'title':title[:180],'company':company[:120]})
    if not existing:
        saved_app=db.career_applications.insert_one({'user_id':user['_id'],'job_id':saved_job.inserted_id,'title':title[:180],'company':company[:120],'url':target[:1000],'status':'applied','notes':'Application page opened from Job Search. Confirm submission and update this status if you have not submitted the application.','created_at':datetime.now(timezone.utc),'updated_at':datetime.now(timezone.utc)})
        event(user['_id'],'Application Agent','Application added to tracker',f'{title} at {company or "the selected employer"} was added to your application tracker.',related_id=str(saved_app.inserted_id))
    return RedirectResponse(target,status_code=303)

@router.post('/jobs/{job_id}/track')
def track_job(request:Request,job_id:str):
    user=login_required(request); jid=oid(job_id)
    if not user:return RedirectResponse('/login',303)
    job=db.career_jobs.find_one({'_id':jid,'user_id':user['_id']}) if jid else None
    if job and not db.career_applications.find_one({'user_id':user['_id'],'job_id':jid}):
        db.career_applications.insert_one({'user_id':user['_id'],'job_id':jid,'title':job['title'],'company':job['company'],'url':job.get('url'),'status':'saved','notes':'','created_at':datetime.now(timezone.utc),'updated_at':datetime.now(timezone.utc)})
        event(user['_id'],'Application Agent','Started tracking',f'{job["title"]} added to your application tracker.')
    return RedirectResponse('/applications',303)

@router.get('/applications')
def applications_page(request:Request):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    apps=list(db.career_applications.find({'user_id':user['_id']}).sort('updated_at',-1))
    return page(request,'workspace/applications.html',user,apps=apps)

@router.post('/applications/add')
def add_application(request:Request,title:str=Form(...),company:str=Form(''),application_date:str=Form(''),job_url:str=Form(''),status:str=Form('interested'),notes:str=Form(''),interview_date:str=Form(''),follow_up_date:str=Form('')):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    allowed={'interested','saved','applied','assessment','interview','offer','rejected','withdrawn'}
    doc={'user_id':user['_id'],'title':title.strip()[:180],'company':company.strip()[:120],'url':job_url[:1000],'status':status if status in allowed else 'interested','notes':notes[:3000],'application_date':application_date[:10],'interview_date':interview_date[:10],'follow_up_date':follow_up_date[:10],'created_at':datetime.now(timezone.utc),'updated_at':datetime.now(timezone.utc)}
    if not doc['title']:return RedirectResponse('/applications',303)
    saved=db.career_applications.insert_one(doc)
    event(user['_id'],'Application Agent','Added application',f"Added {doc['title']} at {doc['company'] or 'an employer'}.",related_id=str(saved.inserted_id))
    return RedirectResponse('/applications',303)


@router.post('/applications/{app_id}/delete')
def delete_application(request:Request,app_id:str):
    user=login_required(request); aid=oid(app_id)
    if not user:return RedirectResponse('/login',303)
    if aid:db.career_applications.delete_one({'_id':aid,'user_id':user['_id']})
    return RedirectResponse('/applications',303)


@router.post('/applications/{app_id}/update')
def update_application(request:Request,app_id:str,status:str=Form(...),notes:str=Form(''),interview_date:str=Form(''),follow_up_date:str=Form('')):
    user=login_required(request); aid=oid(app_id)
    allowed={'interested','saved','applied','assessment','interview','offer','rejected','withdrawn'}
    if not user:return RedirectResponse('/login',303)
    if aid and status in allowed:
        app_doc=db.career_applications.find_one({'_id':aid,'user_id':user['_id']})
        db.career_applications.update_one({'_id':aid,'user_id':user['_id']},{'$set':{'status':status,'notes':notes[:3000],'interview_date':interview_date[:10],'follow_up_date':follow_up_date[:10],'updated_at':datetime.now(timezone.utc)}})
        if app_doc and app_doc.get('status') != status:event(user['_id'],'Application Agent','Application status updated',f"{app_doc.get('title','Application')} moved to {status}.",related_id=str(aid))
    return RedirectResponse('/applications',303)

@router.get('/builder')
def builder_page(request:Request, version_id:str=''):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    versions=list(db.career_resume_versions.find({'user_id':user['_id']}).sort('created_at',-1).limit(50))
    jds=list(db.career_files.find({'user_id':user['_id'],'kind':'jd'}).sort('created_at',-1))
    resumes=list(db.career_files.find({'user_id':user['_id'],'kind':'resume'}).sort('created_at',-1))
    source=db.career_files.find_one({'user_id':user['_id'],'kind':'resume','is_default':True}) or db.career_files.find_one({'user_id':user['_id'],'kind':'resume'})
    selected=oid(version_id) if version_id else None
    current=db.career_resume_versions.find_one({'_id':selected,'user_id':user['_id']}) if selected else (versions[0] if versions else None)
    return page(request,'workspace/builder.html',user,versions=versions,source=source,current=current,jds=jds,resumes=resumes,ai_enabled=bool(GEMINI_API_KEY))


def _store_resume_version(user, title, content, template='clean', page_size='A4', margins='normal', **extra):
    safe_content=sanitize_resume_content(content)
    plain=re.sub(r'<[^>]+>', ' ', safe_content)
    plain=re.sub(r'\s+', ' ', plain).strip()
    if not plain:
        raise ValueError('Resume content cannot be empty.')
    version_id=uuid.uuid4().hex
    version_dir=Path(LOCAL_STORAGE_DIR)/'resume_versions'/str(user['_id'])
    version_dir.mkdir(parents=True,exist_ok=True)
    version_path=version_dir/f'{version_id}.html'
    version_path.write_text(safe_content,encoding='utf-8')
    doc={'user_id':user['_id'],'title':(title.strip() or 'Resume version')[:120],
         'content':safe_content,'template':template if template in {'clean','classic','compact','modern','technical','student'} else 'clean',
         'page_size':page_size if page_size in {'A4','Letter'} else 'A4',
         'margins':margins if margins in {'narrow','normal','wide'} else 'normal',
         'storage_path':version_path.as_posix(),'created_at':datetime.now(timezone.utc),**extra}
    inserted=db.career_resume_versions.insert_one(doc)
    return inserted.inserted_id


@router.post('/builder/save')
def builder_save(request:Request,title:str=Form(...),content:str=Form(...),template:str=Form('clean'),page_size:str=Form('A4'),margins:str=Form('normal')):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    try:
        version_id=_store_resume_version(user,title,content,template,page_size,margins)
    except ValueError:
        return RedirectResponse('/builder',303)
    event(user['_id'],'Resume Agent','Saved tailored resume',f'Saved a new resume version: {title[:120]}.',related_id=str(version_id))
    return RedirectResponse(f'/builder?version_id={version_id}',303)


@router.post('/builder/{version_id}/update')
def builder_update(request:Request,version_id:str,title:str=Form(...),content:str=Form(...),template:str=Form('clean'),page_size:str=Form('A4'),margins:str=Form('normal')):
    user=login_required(request); vid=oid(version_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_resume_versions.find_one({'_id':vid,'user_id':user['_id']}) if vid else None
    if not doc:return RedirectResponse('/builder',303)
    safe=sanitize_resume_content(content)
    plain=re.sub(r'<[^>]+>', ' ', safe)
    if not re.sub(r'\s+',' ',plain).strip():
        return RedirectResponse(f'/builder?version_id={version_id}',303)
    version_dir=Path(LOCAL_STORAGE_DIR)/'resume_versions'/str(user['_id'])
    version_dir.mkdir(parents=True,exist_ok=True)
    version_path=version_dir/f'{uuid.uuid4().hex}.html'
    version_path.write_text(safe,encoding='utf-8')
    db.career_resume_versions.update_one({'_id':vid,'user_id':user['_id']},{'$set':{
        'title':(title.strip() or doc.get('title') or 'Resume version')[:120], 'content':safe,
        'template':template if template in {'clean','classic','compact','modern','technical','student'} else 'clean',
        'page_size':page_size if page_size in {'A4','Letter'} else 'A4',
        'margins':margins if margins in {'narrow','normal','wide'} else 'normal',
        'storage_path':version_path.as_posix(),'updated_at':datetime.now(timezone.utc)}})
    event(user['_id'],'Resume Agent','Updated resume version',f'Updated {title[:120]}.',related_id=str(vid))
    return RedirectResponse(f'/builder?version_id={version_id}',303)


@router.post('/builder/{version_id}/rename')
def builder_rename(request:Request,version_id:str,title:str=Form(...)):
    user=login_required(request); vid=oid(version_id)
    if not user:return RedirectResponse('/login',303)
    name=title.strip()[:120]
    if vid and name:
        db.career_resume_versions.update_one({'_id':vid,'user_id':user['_id']},{'$set':{'title':name,'updated_at':datetime.now(timezone.utc)}})
    return RedirectResponse(f'/builder?version_id={version_id}',303)


@router.post('/builder/{version_id}/duplicate')
def builder_duplicate(request:Request,version_id:str):
    user=login_required(request); vid=oid(version_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_resume_versions.find_one({'_id':vid,'user_id':user['_id']}) if vid else None
    if doc:
        new_id=_store_resume_version(user,f"{doc.get('title','Resume')} copy",doc.get('content',''),doc.get('template','clean'),doc.get('page_size','A4'),doc.get('margins','normal'),duplicated_from=vid)
        return RedirectResponse(f'/builder?version_id={new_id}',303)
    return RedirectResponse('/builder',303)


@router.post('/builder/{version_id}/delete')
def builder_delete(request:Request,version_id:str):
    user=login_required(request); vid=oid(version_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_resume_versions.find_one({'_id':vid,'user_id':user['_id']}) if vid else None
    if doc:
        stored=resolve_storage_path(Path(LOCAL_STORAGE_DIR)/'resume_versions'/str(user['_id']),doc.get('storage_path',''))
        if stored:
            try: stored.unlink(missing_ok=True)
            except OSError: log.warning('Could not remove resume version file for %s',vid)
        db.career_resume_versions.delete_one({'_id':vid,'user_id':user['_id']})
    return RedirectResponse('/builder',303)


@router.post('/builder/tailor')
def builder_tailor(request:Request,resume_id:str=Form(...),jd_id:str=Form(...),title:str=Form('Tailored resume')):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    rid,jid=oid(resume_id),oid(jd_id)
    resume=db.career_files.find_one({'_id':rid,'user_id':user['_id'],'kind':'resume'}) if rid else None
    jd=db.career_files.find_one({'_id':jid,'user_id':user['_id'],'kind':'jd'}) if jid else None
    if not resume or not jd:return RedirectResponse('/builder',303)
    content=resume['text']
    note='AI is not configured; the source resume was copied into an editable draft.'
    api=GEMINI_API_KEY
    model=GEMINI_MODEL
    if api:
        try:
            from google.genai import types
            client=create_gemini_client()
            source_text=(resume.get('text') or '')[:10000]
            jd_text=(jd.get('text') or '')[:6500]
            prompt=f'''You are an expert ATS resume editor. Create a targeted, truthful resume using ONLY evidence in the source resume.
TARGET ROLE / JOB DESCRIPTION:
{jd_text}

SOURCE RESUME:
{source_text}

RULES:
- Preserve name, contact details, education, employer names, job titles, dates, project names and certifications exactly as supported.
- Never invent experience, skills, tools, metrics, achievements, employers or qualifications.
- Do not claim a JD keyword as a skill unless the source provides evidence for it.
- Prioritize relevant existing projects and experience; rewrite bullets with strong action verbs and clear outcomes.
- Keep bullets concise, specific and easy to scan. Avoid generic objectives and inflated adjectives.
- Use ATS-friendly headings: PROFESSIONAL SUMMARY, TECHNICAL SKILLS, EXPERIENCE, PROJECTS, EDUCATION, CERTIFICATIONS. Include only sections supported by evidence.
- Return plain text with clear section headings and concise bullets. No commentary, markdown fences or fabricated placeholders.
- Aim for a focused one-page early-career resume where evidence permits.'''
            response=generate_content_with_retry(client,model=model,contents=prompt,config=types.GenerateContentConfig(temperature=0.2,max_output_tokens=5000))
            generated=(response.text or '').strip()
            if generated and len(generated)>250:
                content=generated
                note=f'AI-tailored with {model}. Review all claims before using this version.'
            else: note='AI returned an incomplete draft; original resume text was retained.'
        except Exception as exc:
            log.warning('Resume tailoring failed (%s); preserving source resume.', type(exc).__name__)
            note='AI service unavailable; original resume text retained for manual editing.'
    version_id=_store_resume_version(user,title,content,'clean','A4','normal',source_resume_id=rid,target_jd_id=jid,note=note)
    event(user['_id'],'Resume Agent','Tailored resume draft',note,related_id=str(version_id))
    return RedirectResponse(f'/builder?version_id={version_id}',303)


@router.get('/builder/{version_id}/docx')
def builder_docx(request:Request,version_id:str):
    user=login_required(request); vid=oid(version_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_resume_versions.find_one({'_id':vid,'user_id':user['_id']}) if vid else None
    if not doc:return RedirectResponse('/builder',303)
    payload=render_docx(doc.get('content',''),doc.get('template','clean'),doc.get('page_size','A4'),doc.get('margins','normal'))
    filename=f"careerpath-resume-{str(vid)[:10]}.docx"
    return StreamingResponse(BytesIO(payload),media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',headers={'Content-Disposition':f'attachment; filename="{filename}"','Cache-Control':'private, no-store'})


@router.get('/builder/{version_id}/pdf')
def builder_pdf(request:Request,version_id:str):
    user=login_required(request); vid=oid(version_id)
    if not user:return RedirectResponse('/login',303)
    doc=db.career_resume_versions.find_one({'_id':vid,'user_id':user['_id']}) if vid else None
    if not doc:return RedirectResponse('/builder',303)
    payload=render_pdf(doc.get('content',''),doc.get('template','clean'),doc.get('page_size','A4'),doc.get('margins','normal'))
    filename=f"careerpath-resume-{str(vid)[:10]}.pdf"
    return StreamingResponse(BytesIO(payload),media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="{filename}"','Cache-Control':'private, no-store'})

@router.get('/roadmap')
def roadmap_page(request:Request):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    tasks=list(db.career_roadmap.find({'user_id':user['_id']}).sort([('status',1),('created_at',-1)]))
    events=list(db.agent_events.find({'user_id':user['_id']}).sort('created_at',-1).limit(8))
    return page(request,'workspace/roadmap.html',user,tasks=tasks,events=events)

@router.post('/roadmap/add')
def roadmap_add(request:Request,title:str=Form(...),skill:str=Form(''),priority:str=Form('medium')):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    db.career_roadmap.insert_one({'user_id':user['_id'],'title':title[:180],'skill':skill[:100],'priority':priority if priority in {'low','medium','high'} else 'medium','status':'todo','source':'manual','created_at':datetime.now(timezone.utc)})
    return RedirectResponse('/roadmap',303)

@router.post('/roadmap/{task_id}/toggle')
def roadmap_toggle(request:Request,task_id:str):
    user=login_required(request); tid=oid(task_id)
    if not user:return RedirectResponse('/login',303)
    task=db.career_roadmap.find_one({'_id':tid,'user_id':user['_id']}) if tid else None
    if task:db.career_roadmap.update_one({'_id':tid},{'$set':{'status':'done' if task.get('status')!='done' else 'todo','updated_at':datetime.now(timezone.utc)}})
    return RedirectResponse('/roadmap',303)

@router.get('/activity')
def activity_page(request:Request):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    events=list(db.agent_events.find({'user_id':user['_id']}).sort('created_at',-1).limit(80))
    return page(request,'workspace/activity.html',user,events=events)


@router.get('/notifications')
def notifications_page(request: Request):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    items=list(db.career_notifications.find({'user_id':user['_id']}).sort('created_at',-1).limit(100))
    return page(request,'workspace/notifications.html',user,notifications=items,unread=db.career_notifications.count_documents({'user_id':user['_id'],'read':False}))

@router.post('/notifications/read-all')
def notifications_read_all(request: Request):
    user=login_required(request)
    if not user:return RedirectResponse('/login',303)
    db.career_notifications.update_many({'user_id':user['_id'],'read':False},{'$set':{'read':True,'read_at':datetime.now(timezone.utc)}})
    return RedirectResponse('/notifications',303)

@router.post('/notifications/{notification_id}/read')
def notification_read(request: Request, notification_id: str):
    user=login_required(request); nid=oid(notification_id)
    if not user:return RedirectResponse('/login',303)
    if nid:db.career_notifications.update_one({'_id':nid,'user_id':user['_id']},{'$set':{'read':True,'read_at':datetime.now(timezone.utc)}})
    return RedirectResponse('/notifications',303)
