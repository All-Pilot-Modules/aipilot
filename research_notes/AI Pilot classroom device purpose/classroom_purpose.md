# Classroom purpose and adoption evidence

## What recurring classroom job would justify a dedicated AI Pilot device?

### Takeaway
Recommend **AI Pilot Classroom Hub: a teacher-controlled practice and catch-up system that keeps working on the school's local network when internet is unavailable**. Its initial job should be to turn one teacher-approved course unit into short practice, hints, and a clear list of who needs help; being used in every lesson is unnecessary if a teacher schedules and values it repeatedly.

### Cited Findings
- EEF's evidence-informed guidance says to start from a teaching/learning need, plan implementation and support, and evaluate costs; examples include improving assessment accuracy and practice quality/quantity. Hardware novelty alone is an inadequate rationale. [EEF guidance](https://educationendowmentfoundation.org.uk/education-evidence/guidance-reports/digital)
- Kolibri already supports local-network delivery without internet, teacher-assigned lessons and quizzes, instant exercise feedback, and coach progress reports. This validates the architecture as an established category, while also creating a high bar for reinventing it. [Learning Equality product description](https://learningequality.org/kolibri/about-kolibri/)
- **Concrete recurring use:** PEAS reports using Kolibri in 15 Ugandan schools for targeted literacy/numeracy/digital-skills support. Students receive contextually relevant materials at their level in one scheduled 80-minute ICT-lab lesson per week, with reading/video and practice questions providing immediate feedback. This is an implementer's adoption report, not a controlled attribution of learning gains to Kolibri. [PEAS deployment account](https://www.peas.org.uk/news/peas-celebrates-international-girls-in-ict-day/)
- OECD documents Kolibri across ten connected learning hubs in Jordan and reports a Pennsylvania regional educational agency distributing relevant Kolibri resources on Raspberry Pis to learners without consistent home connectivity. This is historical deployment evidence, not a claim about AI Pilot or current hardware performance. [OECD case study](https://www.oecd.org/en/publications/how-learning-continued-during-the-covid-19-pandemic_bbeca162-en/full-report/component-32.html)
- EEF's recommendation on assessment says the teacher's use of information and pupil action on feedback matter more than collection mechanism; technology may improve collection speed and support workload. [EEF recommendation summary](https://d2tic4wvo1iusb.cloudfront.net/eef-guidance-reports/digital/EEF_Digital_Technology_Summary_of_Recommendations.pdf?v=1635355216#page=1)

### Inferences
- **Best initial audience (assumption to validate):** an instructor who teaches a mixed-attainment foundational or introductory course, has shared or learner-owned devices, and loses access to digital practice because of internet reliability or cost. Choose one course and learner group before building a generic all-subject AI teacher. The code review reports Banner ID/Brockport UI context, so do not assume the existing audience is K–12; school examples below validate a workflow category rather than demand from the current users.
- **Suggested first workflow:** teacher chooses current course material, approves a short question set and hints; learners connect to a local Wi-Fi network and complete 10–15 minutes of practice; teacher sees misconceptions and groups pupils for support; a later independent check tests whether they learned. A scheduled weekly catch-up session is equally valid where normal lessons cannot accommodate devices.
- The value proposition is **“Find who is stuck and give them approved practice, even when the internet is down.”** Not “put a chatbot inside a Raspberry Pi.”
- Parent agent's code findings (actual file references belong in code-review notes): existing uploaded course docs, generated/reviewed questions, attempts/mastery, feedback/teacher grading, and course-grounded tutor closely fit the hub. Preserve that teacher workflow instead of starting a different voice-robot product.
- The distinguishing proposition beyond Kolibri should be easier preparation from the teacher's existing course documents plus useful misconception reporting, with teacher approval and source-grounded assistance. Generic offline content plus quizzes already has mature alternatives.

### Gaps
- We do not yet know country, age, curriculum, language, devices, power reliability, internet costs, a named teacher, or whether that teacher actually experiences the proposed problem.
- No source establishes demand or learning impact for AI Pilot itself. The proposed workflow is a product hypothesis requiring observation and a pilot.

## Which deployment form makes sense, and when is a Pi unnecessary?

### Takeaway
Prefer a **local multi-device hub** when learners have client devices and internet is the binding constraint. A one-screen standalone device is useful only for a defined rotation, library station, or targeted intervention; it cannot plausibly provide simultaneous individual help to an entire class.

### Cited Findings
- RACHEL clients can use Wi-Fi and a browser. Its deployment guidance advocates a small focused pilot, one or two teacher advocates, teacher-driven curriculum choices, ongoing support and measurement. It explicitly notes that unreliable/expensive/slow internet can motivate use even where internet exists. [World Possible deployment FAQ](https://worldpossible.org/pages/main-faqs)
- World Possible now advertises RACHEL 6 with offline natural-language content search. Therefore “offline AI educational box” alone is not a unique product claim; advertised capability is not independent efficacy evidence. [World Possible](https://worldpossible.org/)
- Raspberry Pi Foundation promotes formative questioning to surface misconceptions, program comprehension/debugging activities, and physical computing projects. These support an alternative coding-lab use case if the target school teaches computing. [Raspberry Pi computing pedagogy](https://www.raspberrypi.org/teach/pedagogy)
- The Foundation already offers free coding projects, including Python and physical computing, so a coding product must add useful guidance or assessment beyond access to generic lessons. [Raspberry Pi projects](https://projects.raspberrypi.org/pathways/)

### Inferences
| Option | Recurring purpose | Pi justification | Constraint / judgment |
|---|---|---|---|
| Local classroom hub | Short practice, exit checks, catch-up groups, teacher reports | School-owned always-available server; works without WAN after materials are prepared | Strongest fit with current code. Needs client devices, local Wi-Fi, and tested capacity. |
| Single touchscreen tutoring station | Library study, learning corner, scheduled small-group rotation | Dedicated available station where no spare PC exists | Small throughput; avoid claiming whole-class personalized learning from one screen. |
| Teacher display appliance | Project approved examples/questions on existing TV/projector | Dedicated classroom access without teacher bringing laptop | Less incremental value if teacher already has a reliable laptop; responses may need paper or group discussion. |
| Coding/physical-computing lab | Students code sensors/LEDs and get hints/debugging practice | Direct access to physical inputs/outputs provides a hardware-specific reason | Stronger hardware differentiation, narrower curriculum and substantial scope change. |
| Browser on an existing laptop | Same practice/assessment workflow | No new Pi needed initially | Best first validation if internet and hardware are already sufficient; an existing laptop can also be local server. |

- **Default product boundary:** reusable local web application, packaged for Raspberry Pi as one deployment option, not a Pi-exclusive rewrite. Validate the educational workflow on available hardware before purchasing multiple devices.
- If the school has zero learner devices, a server does not solve access. Choose supervised rotations at a screen, a projector-plus-paper workflow, or budget for shared clients. A Pi board's price alone is not total deployment cost: clients/display, storage, power, networking, enclosure, support and content preparation also matter.
- A disconnected hub should still deliver approved content, quizzes, saved progress and reports if generative AI is unavailable. Online content preparation followed by offline execution is a credible first product. Whether fully local live AI is good enough belongs to the hardware/software benchmark, not the product promise.
- Treat classroom concurrency separately from AI inference concurrency. Serving twenty quiz pages is not proof that twenty simultaneous AI conversations are feasible.

### Gaps
- No classroom concurrency or local model quality/latency evidence was evaluated here; another research stream covers hardware. Do not manufacture a student capacity number.
- “Lower cost than laptops” and “private by default” would need actual bill of materials and data-flow review. Local hosting alone does not guarantee either.

## What evidence and pilot would justify continuing?

### Takeaway
Start with one willing teacher, one class, one curriculum unit and a scheduled four-week feasibility pilot. Judge whether the teacher voluntarily reuses it, whether it reduces a real task burden, and whether students improve on independent work; a short pilot can justify another iteration, not establish broad causal efficacy.

### Cited Findings
- A World Bank randomized evaluation in Nigerian secondary education reports positive outcomes for a **six-week teacher-supported tutoring program** using GPT-4-powered Copilot with curriculum-aligned English practice. Its published composite effect is 0.31 standard deviations. This is evidence for a structured program; it does not isolate hardware, offline local models, AI alone, or an unsupervised replacement teacher. [World Bank reproducibility record](https://reproducibility.worldbank.org/catalog/419)
- The underlying working paper describes twelve 90-minute computer-lab sessions with teacher guidance and reports an English effect around 0.24 standard deviations in the body (abstract rounds differently); use “about 0.24” or omit the figure to avoid false precision. [World Bank working paper](https://documents1.worldbank.org/curated/en/099548105192529324/pdf/IDU-c09f40d8-9ff8-42dc-b315-591157499be7.pdf)
- The Kolibri FLY evaluator describes mixed-method assessment across refugee/host-community implementations, considering product, people and process. Its public project page describes implementation evaluation; it should not be cited as an RCT establishing Kolibri learning gains. [Open Development and Education evaluation](https://www.opendeved.net/programmes/kolibri-fly)

### Inferences
**Suggested pilot, all numbers below are proposed acceptance criteria, not external research results:**
1. Observe two real lessons and ask the teacher to identify a repeated costly task (e.g., finding which students still misunderstand fractions). Record current preparation, marking, setup time and internet failures.
2. Select one class/unit, one teacher owner, a weekly catch-up or recurring short-practice slot, and a small shared-device group. Prepare a small approved question bank with answers/hints. Test on an existing laptop first.
3. Run a four-week feasibility pilot. Log scheduled and completed sessions, learner completion, teacher preparation/review time, help required, interruptions, errors and whether reports led to a specific teaching action.
4. Suggested continuation gates: at least 80% of scheduled sessions complete; teacher can start a session in under three minutes without developer help; teacher reports a tangible net time saving after preparation; teacher requests continued use; no unacceptable content errors remain unresolved. Define exact thresholds jointly before testing, rather than cherry-picking later.
5. Assess learning with short **unaided** questions before/after and later retrieval, not chatbot answer quality or dashboard points alone. Where practical compare similar content/groups with the teacher's usual practice; small samples and nonrandom comparisons cannot prove causality.
6. Continue to a longer pilot only if the local device solves a real availability/connectivity problem beyond the app on existing hardware. If use is occasional or teacher burden grows, narrow the workflow or drop the special hardware.

**Immediate next decision:** find one real instructor and a timetable slot. Current university-course/Banner-ID UI means a campus introductory-course catch-up session may be the nearest initial audience; in a reliably connected campus, the Pi may add no value and the app alone may be the right outcome. The most valuable user question is “Which school/class can we test this with, and what devices and internet do they already have?” That answer is more consequential than touchscreen or microphone selection.

### Gaps
- We cannot promise universal classroom adoption, a specific learning gain, or an ROI without school-specific costs and observations.
- No evidence here supports using the device as a full teacher replacement. The strongest sources involve teacher-selected materials, guidance, practice and feedback.
