# careerpath.ai

**Your career. One intelligent platform.**

A responsive career workspace built with FastAPI, Jinja2, MongoDB, LangGraph stateful workflows and local ML scoring. It connects saved resumes and job descriptions to matching, interview preparation, job discovery, resume versions, application tracking, and a skill-growth roadmap.

## Product workflow

1. Create an account and save a resume and one or more job descriptions in **My library**.
2. Run **Resume match** using the saved documents. The analysis uses CareerPath’s five-dimension weighted evidence engine, with an auditable evidence ledger and optional Gemini narrative feedback.
3. The match creates a linked preparation attempt. Start the timed assessment or recorded interview directly from the report. The existing assessment/interview engines are retained.
4. Use **Discover jobs** to search JobsForce India (no API key required) or manually add opportunities. Save a role to the application tracker.
5. Use **Resume studio** to create versions. Gemini-assisted tailoring is optional and is instructed not to invent experience, skills, dates or metrics. Review every generated line.
6. Use **Growth roadmap** to track missing skills from match analyses and your own goals.
7. **Agent activity** records what each workflow agent did.

## Stack

- FastAPI + Uvicorn
- Jinja2 templates and responsive HTML/CSS/vanilla JS
- MongoDB Atlas via PyMongo
- PDF text extraction with PyMuPDF; DOCX extraction with python-docx
- Gemini API optional for contextual analysis, resume tailoring and question/evaluation generation
- Groq API optional for audio transcription
- JobsForce India public API for live job discovery (no key/signup/card)

See [API_SETUP.md](API_SETUP.md) for optional no-card Gemini/Groq key setup and [DEPLOYMENT.md](DEPLOYMENT.md) for Render/Docker deployment.

## Windows 11 setup

### 1. Requirements

- Python 3.11 or 3.12 recommended
- MongoDB Atlas account (or a reachable MongoDB instance)
- Optional API keys: Gemini and Groq (both have free no-card access; Groq may request phone verification)

### 2. Create MongoDB database

1. Create a free MongoDB Atlas cluster.
2. Create a database user and allow your current IP in Network Access.
3. Copy the Python driver connection string.
4. The database does not need to be manually populated. Set `MONGODB_DATABASE=careerpath`; MongoDB creates the database and collections on the first successful write.

### 3. Install and configure

Open PowerShell in the extracted `careerpath.ai` folder:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\setup.ps1
notepad .env
```

Set at least:

```dotenv
MONGODB_URI=mongodb+srv://<db-user>:<db-password>@<cluster-host>/?retryWrites=true&w=majority&appName=careerpath
MONGODB_DATABASE=careerpath
SECRET_KEY=<long-random-secret>
```

Do not include angle brackets in the actual URI. URL-encode special characters in the database password. The database name is selected by `MONGODB_DATABASE` and will be created automatically on first write.

Optional keys:

- `GEMINI_API_KEY`: contextual analysis, tailored resume drafting, assessment/interview generation and evaluation.
- `GROQ_API_KEY`: speech-to-text for recorded interview answers.
- `JOB_PROVIDER=jobsforceindia`: public live job listing search. No key or account is required; manual opportunity entry remains available.

### 4. Run

```powershell
.\start.ps1
```

`start.ps1` uses the project virtual environment and starts Uvicorn. You can also run `python run.py` after activating `.venv`.

Open http://127.0.0.1:8000. Register a new account. Check http://127.0.0.1:8000/health for the MongoDB ping status.

## API / environment reference

| Variable | Required | Purpose |
|---|---:|---|
| `MONGODB_URI` | Yes | MongoDB connection string |
| `MONGODB_DATABASE` | Yes | Database name; defaults to `careerpath` in this guide |
| `SECRET_KEY` | Yes | Session cookie signing |
| `GEMINI_API_KEY` | No | AI analysis and generation |
| `GEMINI_MODEL` | No | Defaults to `gemini-3.5-flash-lite` |
| `GROQ_API_KEY` | No | Audio transcription |
| `JOB_PROVIDER` | No | JobsForce India public job search |
| `COOKIE_SECURE` | No | Set `true` behind HTTPS in production |

## Architecture: unified LangGraph agent workflow

All resume/JD analysis entry points now delegate to one graph in `app/agents/orchestrator.py`. The separate `career_graph.py` module is retained only as a compatibility wrapper, preventing different pages from silently using different scoring pipelines.

The matching graph runs these bounded nodes in order:

1. **Resume Intelligence Agent** — extracts recognised skills, word count and section signals using local parsing tools.
2. **Job Requirement Agent** — extracts required and preferred skill signals from the job description.
3. **Evidence & Scoring Agent** — runs the weighted evidence engine. This is the sole authority for the match score.
4. **Semantic ML Agent** — calculates a supplementary TF-IDF semantic similarity signal (or optional SentenceTransformer embedding when installed). It never overwrites the evidence score.
5. **Career Reasoning Agent** — when `GEMINI_API_KEY` is configured, reviews the structured evidence and returns constrained JSON recommendations/questions. If unavailable or invalid, the graph records a fallback and continues.
6. **Conditional strategy branch** — routes to a Skill Gap Agent or Strength Strategy Agent according to the deterministic match and missing-skill evidence.
7. **Workflow Supervisor** — validates and packages the score, semantic signal, recommendations, roadmap and agent trace.

This is tool-using and conditionally routed agentic behaviour with a bounded workflow and auditable state, not an unrestricted autonomous agent swarm. Gemini cannot alter scores or create evidence. Workflow steps are stored in MongoDB. The job discovery graph separately calls the JobsForce India search tool and conditionally ranks results against resume text.

The assessment and interview agents remain specialised workflows: question generation, answer recording, optional Groq transcription, rubric-based evaluation and report generation. They are not claimed to be part of the resume matching graph.

## Scoring design

The match score is not an LLM's unsupported guess. The existing analysis service detects required and present skills, computes overlap and checks basic resume signals. Gemini may add contextual strengths and recommendations when enabled. The score is an estimate based on extracted text; it does not guarantee an ATS result or an interview.

The release includes local scikit-learn TF-IDF word/bigram features with cosine similarity as a machine-learning text signal, blended with explicit evidence checks. It is not a separately trained hiring prediction model. Training a predictive model responsibly would require a large, consented and labelled dataset of resumes, job descriptions and meaningful outcomes; synthetic labels would create misleading scores.

## Important limitations to verify before a public launch

- Live job search uses the JobsForce India public read-only API (no key/signup/card), is subject to provider coverage and rate limits, and results can close or change. Hybrid filtering is best-effort because provider filter support is limited.
- Gemini and Groq features require valid API keys and network access. Without them, local scoring, fallback questions, manual resume editing and browser speech playback remain available. Groq transcription/translation is optional.
- Scanned PDFs may require OCR; this release extracts selectable PDF text.
- Resume builder exports DOCX. Its editor is text-first, not a drag-and-drop visual design suite.
- Authentication uses signed sessions and hashed passwords. Email verification, password reset, full CSRF/rate-limit hardening, production monitoring and a formal privacy/deletion workflow should be added before handling real public users.
- The project was syntax/template checked in this build environment. Full end-to-end validation requires your MongoDB instance and provider credentials; run the smoke test below after configuration.

## Smoke test

1. Start the server and open `/health`.
2. Register and log in.
3. Upload a text-based PDF/DOCX resume and paste a JD into My library.
4. Run Resume match; confirm the result links to the timed assessment and recorded interview.
5. Complete a short assessment/interview test and check History/Report.
6. Add a manual job, track it, and change its application status.
7. Add a roadmap task and mark it complete.
8. Save a resume version and download the DOCX.

## Project layout

```text
app/
  agents/       # persistent workflow orchestration
  routes/       # auth, legacy assessment/interview, workspace features
  services/     # resume parsing, scoring, question generation, transcription
  templates/    # Jinja2 pages
  static/css/   # responsive design system
storage/        # local uploaded documents and audio; do not commit
.env            # local secrets; do not commit
```


### What differentiates the MVP?

CareerPath calculates resume-to-JD fit with a reproducible weighted evidence engine. It evaluates skill coverage, role-context overlap, action/quantified evidence, qualifications and extracted-text structure. Reports show the score dimensions, confidence and source excerpts for matched/missing requirements. Gemini can enrich the narrative but cannot change the score. The assessment and interview prep use the detected gaps, and the local interview fallback uses a four-part answer rubric rather than word count alone. This is an explainable heuristic—not a trained predictive model or official ATS score.

## Updated intelligence and providers

- **LangGraph** now executes the resume → JD requirements → evidence/ML match → career feedback workflow as an explicit state graph. Workflow steps are persisted for auditability.
- **Local ML signal:** scikit-learn TF-IDF (word and bigram features) with cosine similarity supplements the explainable evidence engine. It runs locally without an LLM key or model download. It is not a trained hiring prediction model.
- **Jobs:** JobsForce India public REST API (`https://jobsforceindia.com/api/public/v1/jobs`) is the live discovery source. It is read-only, no key/signup/card; listing coverage and availability are controlled by the provider. Respect its attribution and apply links.
- **Speech:** browser speech synthesis reads interviewer questions. Groq Whisper is optional for recording transcription; set `GROQ_TRANSLATE_TO_ENGLISH=true` to translate multilingual recordings into English for evaluation. Browser voice availability varies by device.
- **Optional LLM:** Google AI Studio Gemini API can enhance narrative feedback and question drafting. Core scoring, job ranking and roadmap generation do not depend on it.

## Latest interface updates

- The interview workspace now uses a full-width interview-room layout with four selectable interviewer portraits (two male-presenting and two female-presenting profiles), question playback controls, recording controls and interview status.
- The four interviewer profiles use the browser's built-in SpeechSynthesis API. The selected profile requests a best-match English voice from voices installed in the browser/OS; exact voice gender, accent and availability therefore vary by device. Cloud TTS is not included.
- Resume analysis includes skill-coverage pie/doughnut charts, dimension radar/line/bar visualizations, a saved agent execution trace and a downloadable PDF analysis report. Charts use actual saved analysis values; they do not fabricate historical trends.
- The default Gemini model is `gemini-3.5-flash-lite`.
- Optional transformer embeddings can be installed with `pip install -r requirements-ml.txt`. Without that optional package, the app uses its scikit-learn TF-IDF semantic similarity fallback.

See `TEST_REPORT.md` for the exact checks completed and the integrations that still require your own credentials/device testing.

## Final deployment additions

- Global styling now uses the green/forest and navy identity consistently; remaining lavender/purple accent values were removed from the shared stylesheet and profile styling.
- Google sign-in is available at `/auth/google` when `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are configured. Register the exact callback URL in Google Cloud OAuth settings.
- The workspace has an in-app notification centre at `/notifications`. Career agent events and application changes create per-user notifications; users can mark one or all as read.
- Job Search's **Apply & track** action creates a tracker entry before opening the external application page. The tracker note asks the user to confirm submission, since the app cannot observe whether an external employer form was completed.
- Private Supabase Storage is supported for source-library uploads, standalone analysis files, interview recordings and transcripts. Local development continues to use local storage by default.
- Follow `DEPLOYMENT.md` for the exact GitHub → Atlas → Supabase bucket → Render → Google OAuth → Cloudflare DNS setup.

## Validation status

Static Python compilation and Jinja compilation were run after these changes. The local object-storage write/read/delete smoke test passed. A complete live app test could not be run in this execution environment because the MongoDB Python driver (`pymongo`) is not installed and no external Atlas, Supabase, Google OAuth or Render credentials are available. Run the full test suite after installing `requirements.txt` and configuring `.env`.
