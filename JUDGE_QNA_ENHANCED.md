# Judge Interview Q&A — Enhanced Answers
## 江苏省大学生计算机设计大赛
### Campus Activity Management System (Unistar)

---

## 1. Core Innovation & Differentiation

**Q1: What exactly is innovative about your project? How does it differ from existing event apps?**

> Our innovation is not in building another event publisher — it's in solving three real campus pain points that existing tools ignore:
>
> **1. Anti-cheating attendance.** We use a **TOTP-based rotating QR** (RFC 6238). Instead of fetching new QR images from the server every few seconds (which would crush the backend with 50+ volunteer devices polling simultaneously), the server provisions a **cryptographic seed** once. The volunteer's app generates time-bound tokens **locally**, and the backend validates the cryptographic envelope against the current timestamp. This eliminates screenshot-replay attacks without server load.
>
> **2. High-concurrency fair registration.** We implemented a **"Redis-First Atomic Vending Machine"** pattern. Slot allocation runs inside a single-threaded **Redis Lua script** using `redis.call("TIME")` for microsecond-precision arrival ordering. This replaced our earlier PostgreSQL `SELECT FOR UPDATE` approach which caused deadlocks and 504 timeouts under 500+ concurrent users.
>
> **3. Multi-track polymorphic events.** Real events aren't one-dimensional. A tech conference might have "General Audience" (direct join), "Volunteers" (approval), and "Competitors" (approval + questionnaire). We use **Domain-Driven Design with SQLModel** — each `Activity` owns multiple configurable `RegistrationTracks` with independent capacity, waitlist policies, and **dynamic JSONB questionnaire schemas**.

**Q6: Why not simply use WeChat groups?**

> WeChat groups have three fundamental failures for campus activity management:
>
> **Fragmented data.** Notifications get buried. Registration is first-come-first-served through chaotic message scrolling. There is no reliable attendance record — the physical stamp system is easily forged.
>
> **No analytics.** University authorities have zero visibility into participation trends, organization performance, or governance metrics.
>
> **No integrity.** Anyone can claim attendance. Anyone can screenshot a QR. Our system provides cryptographic proof of attendance through TOTP, and administrators get dashboards with real participation statistics.
>
> We built an **end-to-end ecosystem**: publishing → multi-mode registration → cryptographic attendance → analytics → AI-assisted screening — all in one place.

**Q10: Why English-first UI? Why multilingual support?**

> Our target users include **international students and international departments within Chinese universities**. These students already operate in English academically. An English-first interface reduces their participation barrier to zero.
>
> The architecture is designed for **expandable i18n** — adding new languages means adding translation files, not rewriting UI. Our goal is inclusion: every student, regardless of language background, should be able to discover, register for, and attend campus activities with equal ease.

---

## 2. Registration Algorithm & Fairness

**Q2: How does your fair registration algorithm work? Walk us through the architecture.**

> We designed a **two-phase, Redis-first atomic allocation** pattern:
>
> **Phase 1 — Slot Vending (Redis Lua script):**
> When a student clicks "Register", the request hits FastAPI and immediately executes a **Redis Lua script** that is atomic and single-threaded by design. Inside the script:
> - We call `redis.call("TIME")` to capture the precise **microsecond** of arrival
> - We check current capacity atomically
> - If slots remain, we decrement capacity and issue a **temporary receipt** (a Redis key with a short TTL)
> - If full, the student is placed on a waitlist with their microsecond timestamp
>
> This avoids **any database lock contention** — no deadlocks, no 504s.
>
> **Phase 2 — Background Persistence (Redis Stream → PostgreSQL):**
> The receipt key signals a **background worker** (consuming from a Redis Stream) to write the registration record to PostgreSQL. This gives us **eventual consistency** — the user gets immediate feedback while the database write happens asynchronously.
>
> Priority weighting combines: timestamp (primary), participation history, and dynamic factors like past no-shows.

**Q11: What happens when 500 students try to register for 50 slots simultaneously?**

> We've tested exactly this scenario. The Redis Lua script handles it at **microsecond granularity**:
>
> - All 500 requests hit FastAPI's async workers simultaneously
> - Each request calls the atomic Lua script — Redis executes them **one at a time** by design
> - The first 50 microsecond-timestamped requests get slots; the remaining 350 get waitlisted with their precise position
> - The database is never a bottleneck because writes are deferred to background workers
>
> In our load tests, this pattern eliminated the deadlocks and 504 timeouts we saw with the PostgreSQL-lock approach. Response time stays in the **milliseconds** per request.

**Q15: Why not use a pure lottery system?**

> A pure lottery is opaque — students cannot understand why they did or did not get a slot. It also removes incentive for genuine engagement.
>
> Our hybrid approach: **timestamp ordering** ensures transparency (first to register gets priority), while **dynamic weighting** adjusts for factors like participation history. Students can see exactly when they registered and understand their position. This is explainable and fair.

**Q12: How do you prevent fake accounts or abuse?**

> Three layers:
>
> 1. **School email verification** — only `*.edu.cn` or university-domain emails are accepted
> 2. **Contextual RBAC** — our JWT system cryptographically verifies not just *who* you are, but *what context* you're acting in. A student cannot impersonate a President because the token lacks the organizational ownership claim.
> 3. **Behavioral scoring** — users with repeated no-shows or excessive withdrawals receive lower priority weighting in future registrations.

---

## 3. Check-in & Anti-Cheating Design

**Q3: Why TOTP instead of a normal static QR code?**

> A static QR code can be **screenshotted and sent to an absent friend via WeChat** in seconds. This is the #1 cheating method in campus attendance.
>
> Our TOTP system (RFC 6238) works differently:
> - The backend provisions a **secure cryptographic seed** to authorized volunteer devices once
> - The volunteer's app generates **time-bound tokens locally** — no repeated network fetching
> - Each token is valid for **30 seconds** and cryptographically bound to the current timestamp
> - The backend validates the token's **cryptographic envelope** when scanned
>
> Key advantage: even if someone screenshots the volunteer's QR, it expires within the window. And because the QR is **dynamically drawn client-side** from the TOTP seed, there is no server load from constant QR image regeneration.

**Q23: Can students cheat by screenshotting the TOTP code?**

> No, for three reasons:
>
> 1. **30-second expiry window** — by the time a screenshot is sent and received, the code is likely invalid
> 2. **Single-use validation** — each TOTP token can only be validated once
> 3. **Physical proximity requirement** — volunteers are stationed at checkpoints or walking through the crowd. The student must be physically present to scan the volunteer's device
>
> We also implemented **client-side time-drift correction**: the app syncs with the server's NTP clock during login, so even if the volunteer's phone clock is slightly off, the generated QR remains valid.

**Q19: What role do volunteers play? How does volunteer-based check-in work?**

> The President assigns specific students as **Volunteers** for an attendance session. When the attendance window opens:
>
> - Each volunteer's app receives a **cryptographic seed** from the backend
> - The app locally generates **rotating TOTP QR codes** that refresh automatically
> - Volunteers can be stationed at entry points or **walk through a seated crowd**
> - Attendees scan the volunteer's QR to check in
>
> This requires **physical proximity to an authorized device**, reducing false attendance to near zero. Volunteers also handle identity verification and monitor suspicious behavior.

---

## 4. AI Evaluation Module

**Q4: What does the AI system do? Which model/API? How was it trained?**

> Our AI is an **evaluation assistant for registration questionnaires** — designed to solve the problem of organizers spending hours reading hundreds of repetitive event applications.
>
> **What it does:** When an organizer creates an activity with an approval-required questionnaire, students submit answers. Rather than evaluating manually, the organizer triggers a batch AI evaluation. The AI:
> - Analyzes each answer against the activity's specific requirements
> - Generates a **structured summary** of the applicant's qualifications
> - Produces a **relevance score (0–100)**
> - Provides a clear **admission recommendation**
>
> **Which model:** We use **OpenAI's GPT series via LiteLLM** as our AI gateway. LiteLLM gives us provider-agnostic flexibility to swap to DeepSeek, Claude, or local models without rewriting our core logic. To ensure API reliability, we enforce structured JSON output that strictly parses into our backend data validation schemas (Pydantic).
>
> **Was it trained?** We did not fine-tune a model. Instead, we use dynamic context injection. The specific evaluation criteria defined by the organizer during activity creation are injected directly into the system prompt.
>
> **Human-in-the-loop:** The AI **never auto-accepts or auto-rejects**. It writes its evaluation to the student's registration record. The President makes the final decision via a quick-review dashboard. This is a deliberate design principle — AI as an intelligent filter, not an autonomous decision-maker.

**Q17: What are the AI's limitations and how do you handle them?**

> We designed the backend to mitigate three core LLM limitations:
>
> 1. **High Latency & API Rate Limits** — LLM API responses take several seconds. If a President tried to evaluate 50 applicants synchronously, the web server would hit a 504 Gateway Timeout. **Solution:** We process evaluations **asynchronously using background workers consuming a Redis Stream**. The frontend gets an instant "Evaluating" status, while the worker safely handles API limits natively using exponential backoff routines.
> 2. **Prompt Dependency** — Because we rely on prompt engineering rather than fine-tuning, evaluation quality depends on how clearly the LLM understands what the organizer is looking for. **Solution:** By default, our backend automatically injects the full activity details and questionnaire schema into the system prompt to build the base context. Furthermore, we designed an API payload that accepts a direct evaluation instructions field. This allows the President, at the exact moment they push the "Evaluate" button on their dashboard, to inject specific additional context dynamically into the prompt pipeline safely.
> 3. **Nuance and False Positives** — LLMs can misinterpret highly nuanced or culturally specific answers. **Solution:** Human review remains mandatory. The AI simply sorts the dashboard by relevance score to help the President focus on the best (or worst) candidates first, reducing a 2-hour manual reading task to 5 minutes of verification.

---

## 5. Technical Architecture & Scalability

**Q7: How scalable is your system?**

> Three key scalability decisions:
>
> **1. FastAPI async** — all I/O-bound operations (database queries, Redis calls, external API requests) are async, meaning a single worker can handle hundreds of concurrent connections without blocking.
>
> **2. Redis as the hot path** — registration slot allocation, rate limiting, and temporary state live in Redis. It handles **microsecond-level atomic operations** and is horizontally scalable with Redis Cluster.
>
> **3. Background workers for heavy ops** — AI evaluation and database writes are pushed to **Redis Stream consumers** running in separate worker processes. The web server never waits for slow operations.
>
> Under concurrency testing, we sustained hundreds of simultaneous registration requests with millisecond response times. The architecture supports horizontal scaling by adding more FastAPI instances behind a load balancer.

**Q13: Why FastAPI over Spring Boot or Node.js?**

> Three reasons:
>
> 1. **Async performance** — FastAPI's async-native design gives us Node.js-level throughput with Python's ecosystem. Spring Boot would require significantly more boilerplate and configuration for the same result.
> 2. **Development velocity** — for a student team, FastAPI with Pydantic + SQLModel gave us automatic OpenAPI docs, rigorous data validation, and ORM integration out of the box. We went from idea to working prototype rapidly.
> 3. **Lightweight deployment** — our entire backend runs in Docker containers that start in seconds. Spring Boot's JVM overhead was unnecessary for our use case.
>
> FastAPI provided the best balance of **performance, developer productivity, and operational simplicity** for a student-built production system.

**Q14: Why React Native for the mobile frontend?**

> Two reasons:
>
> 1. **Single codebase, two platforms** — we target both Android and iOS from one TypeScript codebase. For a student team with limited resources, this was essential.
> 2. **Complex UI requirements** — our app needs real-time rotating QR code rendering, server-driven dynamic forms (parsing JSONB questionnaire schemas into live UI), and contextual role-switching (same user can be a student in one view and a President dashboard in another). React Native's ecosystem supports all of this.
>
> We did not need native graphics performance — what we needed was **rapid iteration** and **cross-platform consistency**.

**Q8: How do you ensure data security and privacy?**

> Multi-layered:
> - **Contextual JWT authentication** — every API request cryptographically verifies the user's identity AND their organizational ownership/role context
> - **Dynamic dependency injection** in FastAPI — every route that mutates organization data passes through multi-layered guardrails
> - **Salted password hashing**, HTTPS enforcement, permission-based access control
> - **Minimal data collection** — we store only registration records, attendance history, and basic auth info

**Q16: What user data do you store?**

> Only what's necessary for the system to function:
> - Authentication credentials (hashed passwords, student email)
> - Registration records and attendance history
> - User role and organization membership
>
> We follow the principle of **minimal data exposure** — sensitive information is never stored unless required, and access is strictly permission-controlled.

**Q21: Where is your architecture diagram?**

> Slide 11. It shows:
> - **React Native frontend** → FastAPI REST API
> - **FastAPI** → PostgreSQL (persistent), Redis (hot path/caching), Redis Streams (background workers)
> - **Background workers** → LiteLLM/OpenAI API, Cloudflare R2
> - **Tencent TRTC** for real-time chat
>
> The diagram illustrates the separation between the **synchronous hot path** (Redis for registration) and the **eventual consistency background path** (Redis Stream → PostgreSQL).

**Q22: How would you deploy this at a large university?**

> The system is **fully containerized with Docker Compose**. Deployment options:
> - **University on-premise servers** — the entire stack (FastAPI, PostgreSQL, Redis, workers) runs in containers behind a reverse proxy (Caddy)
> - **Cloud deployment** — Alibaba Cloud, Huawei Cloud, or any cloud provider
> - **Scaling** — PostgreSQL can be configured with read replicas; Redis can run in cluster mode; FastAPI instances scale horizontally
>
> We provide three evaluation paths in our documentation (local web → live backend, Expo Go mobile, full Docker stack) to demonstrate deployment flexibility.

---

## 6. Real-World Validation

**Q5: How did you validate user demand? What measurable results?**

> We deployed and tested during real campus events. Key metrics:
>
> **Check-in time:** Reduced from **1–3 minutes** (manual WeChat/spreadsheet) to **under 30 seconds** per student using TOTP scanning.
>
> **Organizer effort:** Presidents reported significant reduction in manual screening time thanks to the AI evaluation assistant — instead of reading 100+ applications manually, they reviewed AI-generated summaries and made final decisions.
>
> **International student engagement:** The English-first interface measurably increased participation from international students who previously avoided Chinese-only platforms.
>
> **Data integrity:** Zero cases of forged attendance during tested events, compared to the physical stamp system where forgery was common.

**Q9: Can you demonstrate the registration and check-in flow?**

> (Live demo flow:)
>
> 1. **Student logs in** → sees activity feed with multilingual descriptions
> 2. **Opens an event** → sees multi-track options (e.g., "Participant", "Competitor" with questionnaire)
> 3. **Registers** → if approval-based, fills out the questionnaire → receives instant confirmation
> 4. **Organizer dashboard** → President sees pending applications → triggers **AI evaluation** → reviews scores and summaries
> 5. **Approves/rejects** with one tap
> 6. **Day of event** → President opens attendance window → assigns volunteers → volunteers display TOTP QR codes
> 7. **Student scans volunteer's QR** → instant check-in validated
>
> If the network fails during check-in, the app caches the sign-in locally and syncs when connectivity returns.

**Q18: What if the network fails during check-in?**

> Two safeguards:
> 1. **Local caching** — the app stores a pending check-in record locally and automatically submits it when connectivity is restored
> 2. **Offline fallback** — volunteers can manually verify student identity and record attendance, which is synced later
>
> For the TOTP QR specifically, the code is generated **client-side** from the seed, so it works even with intermittent connectivity — the validation happens when the student's device sends the token to the server.

---

## 7. Social & Gamification

**Q20: How does gamification improve participation?**

> We built a **structured Social Module** (similar to "Moments") directly in the app:
> - Students earn **badges and achievements** for attending events
> - Organizations can post official updates, recaps, and notices
> - Students can publish **long-form reflections** tied to activities they attended
>
> This transforms the app from a dry administrative tool into a **thriving campus community ecosystem**. Students build a portfolio of their university life, which creates ongoing motivation beyond individual events.
>
> We also integrated **Tencent TRTC** for real-time group chat tied to specific activities — replacing the chaos of WeChat groups with structured, event-bound communication.

---

## 8. Design Challenges

**Q (Follow-up): What was the hardest technical challenge you solved?**

> The **"Thundering Herd" registration spike** was our toughest problem.
>
> Initially we used PostgreSQL `SELECT FOR UPDATE` row-level locks. When 500 students tried to register simultaneously, the database connection pool filled up with waiting locks, causing **deadlocks and 504 gateway timeouts**. Throughput was only ~50 registrations per second.
>
> We completely re-architected to the **Redis-First Atomic Vending Machine** pattern:
> - Slot allocation in a **single-threaded Redis Lua script** using `redis.call("TIME")`
> - Database writes decoupled via **Redis Stream background workers**
> - Users get instant feedback (receipt or waitlist position)
>
> Result: **millisecond response times** even under 500+ concurrent requests, zero deadlocks.

**Q (Follow-up): How did you handle the QR code security versus server load tradeoff?**

> Standard approach: server generates a new QR image every few seconds → 50+ volunteer devices polling simultaneously → massive server load.
>
> Our solution: **TOTP with client-side generation.** The backend provisions a cryptographic seed once per session. The volunteer's app generates valid time-bound QR codes **locally** using RFC 6238. The server only validates tokens when a student scans.
>
> This means: zero QR-related server load during check-in, plus cryptographic security. We also added **NTP time-drift correction** so the client stays synchronized with the server clock.

---

## 9. Future Plans & Adoption

**Q24: What are your future plans?**

> 1. **Campus SSO integration** — single sign-on with university authentication systems
> 2. **Multi-university event sharing** — allow students from different universities to discover cross-campus events
> 3. **Accessibility improvements** — screen reader support, high-contrast mode
> 4. **Additional languages** — Korean, Japanese, Arabic, etc.
> 5. **Advanced analytics dashboards** — participation trends, organization performance metrics, governance reports for university administration

**Q25: Why should universities adopt this system?**

> Four concrete reasons:
>
> 1. **Participation fairness** — our Redis-based atomic registration eliminates the "fastest click wins" problem and the "screenshot QR cheating" problem
> 2. **Operational efficiency** — organizers save hours on manual screening (AI assistant) and check-in (TOTP scanning)
> 3. **Data integrity** — cryptographic attendance records replace forgeable physical stamps; administrators get real analytics
> 4. **International inclusion** — English-first + expandable i18n removes language barriers for international students
>
> The system is lightweight (Docker containerized), cost-effective (open-source stack), and purpose-built for campus environments.

---

## 10. Open Source & Compliance

**Q (Follow-up): What open-source components did you use?**

> Our stack is built on proven open-source foundations:
>
> **Frontend:** React Native (cross-platform mobile framework)
> **Backend:** FastAPI (async Python web framework), Pydantic + SQLModel (data validation and ORM), LiteLLM (AI gateway abstraction)
> **Database:** PostgreSQL (primary data store)
> **Infrastructure:** Docker + Docker Compose (containerization)
>
> **Third-party integrations:**
> - **Tencent RTC (TRTC)** — real-time group chat UIKit and S2S REST API
> - **Cloudflare R2** — S3-compatible object storage via boto3 SDK
> - **OpenAI API** — LLM evaluation via LiteLLM

---

## Slide Reference Map

| # | Topic | Related Slides | Key Technical Hook |
|---|-------|---------------|-------------------|
| 1 | Core Innovation | 5–6 | TOTP + Redis Lua + DDD multi-track |
| 2 | Registration Algorithm | 7 | Redis-First Atomic Vending Machine |
| 3 | TOTP Check-in | 8 | RFC 6238, client-side generation, NTP sync |
| 4 | AI Evaluation | 8 | LiteLLM + GPT, async workers, human-in-the-loop |
| 5 | Real-World Validation | 20 | 30s check-in, zero forged attendance |
| 6 | WeChat Comparison | 5–6 | End-to-end vs fragmented |
| 7 | Scalability | 11 | Async FastAPI, Redis hot path, bg workers |
| 8 | Data Security | 11 | Contextual JWT, RBAC, minimal collection |
| 9 | Demo Flow | 13–19 | Multi-track → AI eval → TOTP check-in |
| 10 | Multilingual | 5–6 | English-first, expandable i18n |
| 11 | Concurrency | 7–8 | Lua script, microsecond TIME, no deadlocks |
| 12 | Anti-Abuse | 8 | Email verify + RBAC + behavioral scoring |
| 13 | FastAPI Choice | 11 | Async perf + Pydantic + lightweight |
| 14 | React Native Choice | 11 | Cross-platform, server-driven UI |
| 15 | Lottery vs Algorithm | 7 | Transparent timestamp + dynamic weighting |
| 16 | Data Retention | 8 | Minimal + permission-controlled |
| 17 | AI Limitations | 8 | Latency, no fine-tuning, human override |
| 18 | Offline Handling | 8 | Local cache + volunteer fallback |
| 19 | Volunteer Verification | 8 | Cryptographic seed, physical proximity |
| 20 | Gamification | 9 | Moments/badges, TRTC chat, portfolios |
| 21 | Architecture Slide | 11 | Hot path vs eventual consistency |
| 22 | Deployment | 11 | Docker, cloud/on-prem, horizontal scaling |
| 23 | Screenshot Cheating | 8 | 30s expiry, single-use, NTP-corrected |
| 24 | Future Plans | 21–22 | SSO, multi-university, analytics |
| 25 | University Adoption | 21–22 | Fairness + efficiency + integrity + inclusion |

---

*Prepared for 江苏省大学生计算机设计大赛 — answers grounded in actual system architecture*
