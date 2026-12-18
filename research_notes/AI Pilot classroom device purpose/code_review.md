# AI Pilot code and classroom device feasibility

## What does the application actually do?

### Takeaway
AI Pilot is a teacher-managed course practice, assessment, feedback and tutoring platform. Its most natural device extension is a shared classroom learning server or focused practice station, not a newly invented talking robot. Findings are static code inspection only; no app or hardware benchmark was run.

### Cited Findings
- Teacher modules contain assignment configuration for multiple attempts, mastery and guided/free-form chatbot feedback. — [module routes](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/module.py:36)
- Question generation consumes document content and calls OpenAI; currently supported model selection has a hardcoded allowlist and falls back to gpt-4o-mini. — [generation service](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/question_generation.py:21)
- Course tutor retrieves course material, supports teacher instructions, references pages/slides, incorporates student learning observations and applies answer-disclosure policy. These are implemented prompt controls, not proof of guaranteed pedagogical correctness. — [chatbot](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/chatbot.py:60)
- Student answer saving, full-test submission and mastery endpoints exist. — [save answer](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/student.py:733), [submit test](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/student.py:920), [mastery](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/student.py:1798)
- Teacher can approve AI draft feedback or override feedback text and points before release. — [teacher review](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/student_answers.py:638)
- Dashboard insight code computes submission counts, question coverage, scores, repeat attempts and question difficulty; these are submission-based statistics, not evidence that the product improves learning. — [insights](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/dashboard_insights.py:1)
- Students can join without a full account through shared module access code and self-reported Banner ID, receiving a module-scoped token. This is useful existing functionality, but is not strong per-student identity proof. — [join module](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/student.py:45)
- UI explicitly asks for Banner ID, suggesting a university-course context rather than a tested primary-school deployment. — [join screen](/Users/yubraj/Developer/Coding/acm/aipilot/Frontend/app/join/[access_code]/page.js:167)

### Inferences
- Recommended repeated job: teacher opens a short curriculum-aligned practice/exit-ticket activity; learners answer on available browsers; teacher sees which question needs reteaching. Course-grounded tutoring is an optional adjunct.
- A shared server can support several learners at once using their existing devices. A single touchscreen station requires turn-taking, so is better positioned for a library/tutoring corner or small-group intervention than whole-class use.
- The code is not tied to one subject; choose the initial subject and classroom based on a willing teacher, not an assumed primary-school or coding focus.

### Gaps
- No deployment usage, interviews, observed classroom workflow or learning-effect evidence was available in the inspected source. README aspirations are not adoption evidence.
- No runtime verification was performed. Existing working-tree changes were left untouched.

## What prevents a standalone or offline Pi deployment today?

### Takeaway
The web architecture can plausibly be hosted locally, but moving the existing UI onto a Pi does not make the application offline. Cloud AI, document storage and online onboarding must be handled explicitly; a local database URL alone is insufficient.

### Cited Findings
- Next.js/React frontend and Python/FastAPI backend are present. — [frontend dependencies](/Users/yubraj/Developer/Coding/acm/aipilot/Frontend/package.json:1), [backend dependencies](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/requirements.txt:1)
- Backend optionally loads Infisical secrets, falling back to local environment. Configuration validation requires OpenAI, database, JWT and Supabase values. — [config](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/core/config.py:14), [validation](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/core/config.py:79)
- OpenAI client is initialized with required API keys and standard OpenAI endpoint behavior; simply changing model name does not install or run a local model. — [client](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/openai_client.py:30)
- RAG makes a live query-embedding call before pgvector retrieval; preloading document embeddings alone would not make current chat retrieval offline. — [retriever](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/rag_retriever.py:128)
- Document storage explicitly uses Supabase bucket/key references, rejects local-path references, uploads/downloads through its API and issues signed URLs. — [storage](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/document_storage.py:22)
- Database has a SQLite engine branch, but models use PostgreSQL JSONB and pgvector, including a 1536-dimensional HNSW vector index. SQLite is therefore not demonstrated as a drop-in production substitute. — [database branch](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/database.py:13), [module JSONB](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/models/module.py:212), [vector model](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/models/document_embedding.py:27)
- Auth uses bcrypt and JWT locally, so it is not inherently dependent on an external identity provider; ordinary account login requires email verification, and registration sends email. Student guest enrollment avoids that full-account path. — [auth core](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/core/auth.py:15), [account login](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/auth.py:98), [student join](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/student.py:45)
- Frontend defaults to http://localhost:8000 and uses network fetch with retries and no-store; localhost would refer to each learner's own device when serving the UI over LAN. Configure a local host or preferably same-origin API proxy. — [frontend API config](/Users/yubraj/Developer/Coding/acm/aipilot/Frontend/lib/auth.js:3)
- Existing objective scoring can score MCQ, multiple-choice-multiple and fill-blank without AI prose. Its current invocation is conditional, including attempt and visibility policy, and service initialization still assumes OpenAI configuration. It is reusable logic, not an existing complete offline mode. — [objective score helper](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/ai_feedback.py:622), [current gate](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/ai_feedback.py:336)
- Docker backend uses four workers tuned for Cloud Run; appliance resource limits and ARM package installation have not been tested. — [Dockerfile](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/Dockerfile:36)

### Inferences
- Local PostgreSQL plus pgvector is a lower-change starting point than changing the whole schema to SQLite.
- Add a local file-storage adapter behind existing authorization rather than weakening access checks or treating arbitrary paths as downloadable files.
- For offline readiness, pre-provision teacher accounts locally, support teacher-controlled learner codes/PINs, and keep credentials device-specific. Existing self-reported Banner ID should not be mistaken for strong classroom identity.
- Local inference needs an AI-provider abstraction plus a matching local embedding model and re-indexing. Different embedding spaces cannot be mixed merely because dimensions match.

### Gaps
- No Pi hardware, ARM build, memory use, concurrency test, power-failure test or local inference benchmark was available.
- Searches found no service-worker, IndexedDB, navigator.onLine or Workbox implementation in frontend source. This is a bounded search result, not proof that every dependency lacks offline features.
- No Pi appliance provisioning, deployment compose stack, kiosk startup, classroom hotspot or cloud/local sync implementation was located in inspected files.

## What should be built first?

### Takeaway
Recommend a local classroom practice hub with optional screen, built from the existing web app. The primary promise should be that prepared lessons and student work continue without internet, while optional live AI clearly depends on connectivity until separately validated local inference exists.

### Cited Findings
- Existing modules, question flows, teacher review, objective scoring and submission analytics are reusable foundations. — [modules](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/module.py:36), [teacher review](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/api/routes/student_answers.py:638), [objective scoring](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/ai_feedback.py:622), [insights](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/dashboard_insights.py:5)
- Cloud-only document storage and live query embeddings are concrete change points. — [storage](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/document_storage.py:22), [retrieval](/Users/yubraj/Developer/Coding/acm/aipilot/Backend/app/services/rag_retriever.py:128)

### Inferences
1. Validate need with one willing teacher. Choose one recurring 10-minute practice or exit-ticket workflow and one subject/module. If teachers already have reliable internet/devices and no unmet access or operational need, keep the existing web app; no hardware justification is established.
2. Use existing browsers over school LAN or a small dedicated access point. Pi runs production web app, API, local PostgreSQL/pgvector and local documents. Optional attached screen is an administration/status or shared-station interface, not a prerequisite for each student.
3. Add explicit device/offline mode: lazy optional AI initialization; local auth provisioning; local storage adapter; same-origin API routing; prepared activities and teacher-approved hints; deterministic scoring independent of AI; saved submissions; honest pending status for open-ended review.
4. Initially prepare questions and explanations while online, then distribute/import a lesson package. Don't promise a new arbitrary answer offline. Disable unavailable functions clearly or queue eligible work for later, preserving idempotency.
5. Add device operations: start on boot, health/status screen, classroom address/QR, backup/export, tested restore, safe shutdown and an owner for maintenance. Keep one device authoritative initially; cross-device/cloud sync with conflict resolution is a separate feature.
6. Test internet disconnection, power loss/reboot, data restore, reconnect/retry duplicates, access control, objective-score correctness and actual planned classroom concurrency. Load-test before claiming any supported student count.
7. Only benchmark local tutor inference after teachers use the core workflow. Start with one request at a time and evaluate teacher-rated correctness, latency and memory on actual hardware; don't equate model loading with a usable class-wide tutor.

### Gaps
- Hardware budget, student-device availability, school network policy, targeted age/subject, accessibility needs and intended connectivity are still unknown. These affect hardware form factor and deployment priority.
- This recommendation is a product hypothesis supported by code fit, not evidence that teachers will adopt it or that outcomes will improve.
