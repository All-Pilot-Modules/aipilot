# Raspberry Pi technical feasibility

## Which standalone design is useful and feasible?

### Takeaway
Recommend a headless classroom web hub first: one Pi hosts prepared course content, quizzes, student submissions and teacher results; existing student browsers connect over local Wi-Fi. A touchscreen kiosk can be added for a shared practice station, but one screen does not serve a whole class simultaneously.

### Cited Findings
- Kolibri officially tests Raspberry Pi models including 5 and supplies a preconfigured Pi image with a hotspot and local server. Its server works without internet; resources can arrive by USB, or the server can connect by Ethernet for imports. This is direct implementation precedent for the local educational hub, not evidence that AI Pilot already supports it. [Kolibri Pi installation](https://kolibri.readthedocs.io/en/latest/install/raspberry_pi.html)
- Kolibri documentation says a Pi is known to work as a server for facilities with fewer than 30 computers, and recommends practical testing. That statement applies to Kolibri, not AI Pilot or concurrent AI inference. [Kolibri hardware requirements](https://kolibri.readthedocs.io/en/latest/install/system_requirements.html)
- Raspberry Pi publishes a Chromium kiosk tutorial using desktop autostart. An existing web frontend can therefore be presented as an appliance without a native GUI rewrite. [Official kiosk tutorial](https://www.raspberrypi.com/tutorials/how-to-use-a-raspberry-pi-in-kiosk-mode/)
- NetworkManager is the default Raspberry Pi OS networking tool from Bookworm onward; nmcli supports persistent network configuration and headless operation. [Pi configuration](https://www.raspberrypi.com/documentation/computers/configuration.html), [NetworkManager manual](https://networkmanager.dev/docs/api/latest/nmcli.html)

### Inferences
- Recommended architecture: teacher prepares and approves lesson pack while connected → pack imported onto Pi → teacher and students use Pi's local web app → attempts and results stored locally → explicit export/backup; cloud sync only later if required.
- A dedicated box earns its place when internet is unreliable, teacher laptops cannot remain the classroom server, or a school needs a portable preconfigured local service. Where reliable internet and managed laptops already exist, first validate the same workflow in the existing web app; the Pi is optional deployment hardware.
- With student devices, prefer school access point/router plus Ethernet to Pi, subject to school IT configuration. For small disconnected prototypes use Pi hotspot; benchmark coverage and simultaneous clients. An offline Wi-Fi network is still a network and does not require internet.
- Without student devices, choose a scheduled small-group kiosk or projected teacher-led lesson. Do not claim a hub creates missing student terminals.
- No native desktop rewrite required: production web build + local API + local database + file store, with optional browser kiosk pointing to localhost.

### Gaps
- Actual device inventory, network policy, class size, electricity reliability, subject, ages and budget are unknown. Therefore the hub recommendation is conditional, not a validated customer demand finding.
- No AI Pilot ARM64 deployment or classroom concurrency benchmark has been performed.

## What hardware and local AI should be proposed?

### Takeaway
Use a Pi 5 with 8GB RAM as a proposed pilot baseline, good power supply, cooling and durable storage, not a promised minimum or required purchase. Keep real-time generative AI out of the first offline classroom dependency path.

### Cited Findings
- Pi 5 provides a quad-core 64-bit Cortex-A76 processor, RAM variants including 8GB, Gigabit Ethernet, Wi-Fi, USB 3 and PCIe for storage. Raspberry Pi recommends a high-quality 5V/5A supply and says active cooling gives best performance. [Pi 5 specifications and FAQ](https://www.raspberrypi.com/products/raspberry-pi-5/)
- Ollama distributes Linux ARM64 packages and documents a systemd service, so local inference on an ARM64 Linux machine is technically supported. [Ollama Linux](https://docs.ollama.com/linux)
- Ollama's parallel requests consume additional context memory, and multiple models require sufficient memory. Local-only mode can disable cloud functions. These are capacity constraints, not Pi performance measurements. [Ollama FAQ](https://docs.ollama.com/faq)
- Current AI HAT+ 2 uses Hailo-10H and dedicated 8GB memory and supports local LLMs/VLMs; the original AI HAT+ does not support those workloads. Supported models and additional software are required. [Official AI HAT documentation](https://www.raspberrypi.com/documentation/accessories/ai-hat-plus.html)
- Official Hailo setup requires Pi 5, 64-bit Raspberry Pi OS and the relevant model/software packages. [Official AI software guide](https://www.raspberrypi.com/documentation/computers/ai.html)

### Inferences
- Proposed initial kit: Pi 5 8GB, official-quality 27W USB-C supply, ventilated fan case, 128–256GB USB SSD if available (size is a project estimate depending on content), Ethernet cable and existing router/client devices. microSD is acceptable for a disposable prototype. No touchscreen, mic, speaker, camera or accelerator is necessary for the hub MVP.
- Keep source PDFs, approved questions, answer keys, explanations, assignments and attempts local. Multiple-choice scoring and results aggregation can operate deterministically without LLM calls. Free-text responses can be queued for teacher marking rather than falsely presented as offline AI grading.
- Cloud AI can create draft questions and explanations before lessons; teacher approval produces a fixed pack. This retains AI's preparation value while making classroom operation independent of cloud availability.
- Later test a small local model through an inference adapter, with a single request queue, timeout, bounded context and explicit fallback to prepared material. Benchmark answer accuracy, response latency and memory on actual curriculum questions before buying AI accelerators.
- Do not promise "30 simultaneous AI tutors" from Kolibri's ordinary web-serving precedent. Do not infer tokens/second or educational quality from RAM or TOPS.
- Compare full Pi kit cost against an already-owned laptop or refurbished mini PC. Prefer existing hardware for workflow validation; if fully offline interactive tutoring is essential, benchmark candidate mini PCs as well. No current local pricing or total cost quote was established.

### Gaps
- No reliable workload-specific evidence establishes acceptable tutoring latency, local model accuracy or supported concurrent students for this app. Model language/subject quality must be measured separately from ability to load the model.

## How should implementation and reliability be staged?

### Takeaway
First prove one complete offline teaching loop; then package it for automatic startup and reliable recovery. Treat local generative tutoring and cloud synchronization as later capabilities.

### Cited Findings
- Raspberry Pi's kiosk guide describes an overlay filesystem to protect the OS against unexpected power loss, with read-write mode needed for updates. [Official kiosk guide](https://www.raspberrypi.com/tutorials/how-to-use-a-raspberry-pi-in-kiosk-mode/)
- Kolibri's Pi guide explicitly warns to replace its image's default SSH credentials; secure provisioning is a real deployment task even for local learning appliances. [Kolibri Pi guide](https://kolibri.readthedocs.io/en/latest/install/raspberry_pi.html)

### Inferences
- Stage 1: on an existing computer, create an explicit device deployment mode, local file storage adapter, fully local asset bundle, package import/export and clear offline capability indicators. Confirm local login, approved quiz access, submission, scoring and teacher results with internet disconnected.
- Code reviewer reports PostgreSQL-specific types and pgvector. Retain local PostgreSQL initially and test ARM64 dependencies rather than assuming SQLite is a drop-in replacement. Prepared packs may avoid needing online embedding generation during class; any local embedding change requires matching/rebuilding the document index.
- Stage 2: deploy production frontend, API and local PostgreSQL as supervised services or verified ARM64 containers; automatic startup, health screen, restart behavior and fixed local address/QR join instructions. Bind database and inference ports locally; expose only app access. Distinct teacher/student authorization is still needed on trusted Wi-Fi.
- Stage 3: test 5, then 15, then intended class size with actual student clients and realistic submission bursts. Measure p95 page/submission latency, failed writes, data durability and teacher setup time. These are proposed test steps, not claimed capacities.
- Include deliberate internet-loss and reboot tests, persistent database/files outside any read-only OS overlay, backups with restore verification, teacher export, versioned updates with rollback and an ordinary shutdown button. A UPS is conditional on local power conditions.
- Delay two-way cloud sync until needed; IDs, duplicates and conflicting edits create work beyond simply copying a database. Keep a manual pack import/result export MVP.

### Gaps
- Hardware operation, migration compatibility, package integrity, database restore, school-network discovery and safe classroom user separation remain untested. This is a technical plan, not completed implementation.
