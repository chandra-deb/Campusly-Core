# 江苏省大学生计算机设计大赛 — Judge Interview Q&A

> **Project:** CAMS (Campus Activity Management System)
> **Language:** English (Oral Defense)

---

## Theme 1: Core Innovation vs Existing Solutions

### Q1: What is your project's core innovation compared to existing event apps?

**A:** Our focus is not simply event management, but fair participation and cross-cultural accessibility. Unlike traditional event publishing systems, we designed:

- A fairness-oriented **smart registration mechanism** (Redis atomic queues + dynamic priority weighting)
- **Multilingual participation support** lowering barriers for international students
- **Secure dynamic attendance verification** using TOTP (RFC 6238) — replacing static QR codes

We aim to improve **real participation quality**, not just activity publishing.

---

### Q6: Why not simply use WeChat groups?

**A:** WeChat groups are fragmented and difficult to manage at scale. Problems include:

- Lost notifications (messages get buried)
- Unfair registration (first-come-first-served with no safeguards)
- No reliable attendance tracking
- No centralized statistics or analytics

Our platform provides a **complete end-to-end ecosystem**: publishing → registration → attendance → analytics → moderation.

---

## Theme 2: Fairness & Registration Algorithm

### Q2: How does your fair registration algorithm work?

**A:** Requests first enter a **Redis queue**. The system combines:

- **Timestamp ordering** (FIFO fairness)
- **User participation history** (dynamic priority weighting)
- **Redis atomic operations** (Lua scripts) ensure concurrency safety and prevent overbooking

This allows users with slower internet connections to still have a **fair chance**.

---

### Q11: What happens if many students register simultaneously?

**A:** Redis atomic operations ensure:

- No overbooking (slot counts are checked atomically)
- Concurrency-safe slot allocation via Lua scripts
- Consistent queue handling under high load

The system also uses **optimistic locking** and **retry mechanisms**.

---

### Q12: How do you prevent fake accounts?

**A:** We require **school email verification** (university domain enforcement) and **administrator approval**. Users with repeated abuse patterns (e.g., fake registrations or excessive withdrawals) receive lower participation priority in future events.

---

### Q15: Why not use a lottery system for fairness?

**A:** Pure lottery systems reduce **transparency and predictability**. Our hybrid mechanism balances:

- **Time priority** (early birds are rewarded)
- **Fairness weighting** (history-aware, anti-abuse)
- **Explainability** (users understand why they got a slot)

This creates a **better user experience** while still maintaining fairness.

---

## Theme 3: TOTP Check-in & Anti-Cheating

### Q3: Why use TOTP instead of a fixed QR code?

**A:** Static QR codes can easily be **screenshotted or forwarded**. TOTP generates a **time-based one-time code** that refreshes every 30 seconds (RFC 6238 compliant). This significantly reduces:

- Proxy sign-ins
- Replay attacks
- Fake attendance

Even if someone screenshots the code, it **quickly expires**.

---

### Q23: Can users cheat by screenshotting the TOTP code?

**A:** No, because:

- The code **expires every 30 seconds**
- Only **one successful validation is allowed** per code
- Volunteers **verify attendance in real time**

A screenshot becomes **invalid within seconds**.

---

### Q18: What if the network fails during sign-in?

**A:** The app **temporarily caches sign-in data locally** and automatically syncs when connectivity returns. **Offline fallback workflows** are also prepared for emergencies (e.g., manual check-in by volunteers).

---

### Q19: What role do volunteers play?

**A:** Volunteers help:

- Verify student identity
- Monitor suspicious behavior
- Assist during check-in
- Supervise attendance validation

**Human supervision** adds another layer of reliability on top of the technical anti-cheating measures.

---

## Theme 4: AI Moderation Module

### Q4: What does the AI moderation system actually do?

**A:** The AI moderation system is designed as an **assistant tool**, not a fully autonomous reviewer. It helps with:

- **Offensive content detection** (text moderation in registration questionnaires)
- **Duplicate content detection**
- **Spam filtering**
- **Suspicious image identification**

**Final approval is still handled manually** to ensure reliability and avoid false positives.

---

### Q17: What are the limitations of your AI moderation?

**A:** The AI is not perfect and may occasionally produce **false positives or false negatives**. That is why:

- **Human review remains mandatory** for all flagged content
- Moderation thresholds are **adjustable** per event
- Continuous improvement is planned through **future training data** and fine-tuning

---

## Theme 5: Technical Architecture & Scalability

### Q7: How scalable is your system?

**A:** The system uses:

- **FastAPI** for asynchronous high-performance APIs
- **Redis** for high-speed in-memory operations (registration queues, caching)
- **PostgreSQL** for reliable persistent storage

Under concurrency testing, the system handled **hundreds of simultaneous requests** with millisecond-level response times. The architecture can also scale **horizontally** using multiple backend instances behind a load balancer.

---

### Q8: How do you ensure data security and privacy?

**A:** We use:

- **Salted password hashing** (bcrypt)
- **HTTPS encryption** in production
- **JWT authentication** (short-lived access tokens + refresh tokens)
- **Permission-based access control** (multi-role RBAC)

We only collect **necessary user information** and follow the principle of **minimal data exposure**.

---

### Q13: Why FastAPI instead of Spring Boot or Node.js?

**A:** FastAPI provides:

- **Excellent async support** (native `asyncio`)
- **High performance** (on par with Go/Node.js)
- **Rapid development speed** (auto-generated OpenAPI docs, Pydantic validation)
- **Lightweight deployment** (Python ecosystem, Docker-ready)

For a **student team**, it offered the best balance between scalability and development efficiency.

---

### Q14: Why React Native for frontend?

**A:** React Native allows us to maintain a **single codebase for both Android and iOS**, reducing development and maintenance costs. Since our app does not require heavy graphics rendering, React Native provides **more than enough performance** while enabling rapid iteration.

---

### Q21: Which slide contains your architecture diagram?

**A:** The architecture overview is shown on **Slide 11**. It demonstrates:

- React Native frontend
- FastAPI backend
- Redis caching & queue layer
- PostgreSQL database structure
- Cloudflare R2 media storage
- Docker containerization

---

### Q22: How would you deploy this system in a large university?

**A:** The backend is **containerized using Docker** and can be deployed on:

- University on-premises servers
- Cloud platforms (Alibaba Cloud, Huawei Cloud, etc.)

**Redis and PostgreSQL** can also run in **high-availability configurations** (replication, clustering) to handle campus-wide traffic.

---

## Theme 6: User Validation & Real-World Deployment

### Q5: How did you validate real user demand?

**A:** We tested the system during **real student events** such as:

- Programming competitions
- Movie nights
- Debate events

Results showed:

- **Check-in time reduced** from 1–3 minutes to under 30 seconds
- Organizers **saved significant manual effort**
- **International students** were more willing to participate due to the multilingual interface

---

### Q20: How does gamification improve participation?

**A:** The **stamp collection and achievement system** encourages long-term engagement. Students can:

- Collect **event badges** (digital stamps)
- Unlock **achievements**
- Build a **verifiable participation history**

This creates **stronger motivation and retention** compared to one-off registrations.

---

### Q24: What are your future plans?

**A:** Future plans include:

- **Campus SSO integration** (single sign-on with university portals)
- **Multi-university event sharing** (inter-campus collaboration)
- **Accessibility improvements** (screen reader support, WCAG compliance)
- **Additional language support**
- **Advanced analytics dashboards** (heat maps, trend prediction)

---

### Q25: Why should universities adopt this system?

**A:** Because it is **specifically designed for campus environments**. It improves:

- **Participation fairness** (smart registration algorithm)
- **Event management efficiency** (end-to-end digital workflow)
- **Attendance reliability** (TOTP anti-cheating)
- **International student inclusion** (multilingual interface)

The system supports **modern digital campus initiatives** while remaining **lightweight and cost-effective**.

---

## Theme 7: Live Demo & System Reliability

### Q9: Can you demonstrate the registration and check-in process?

**A:** (Proceed with live demo)

Demonstrate:

1. User registration / login
2. Browse events
3. Register for an event
4. View dynamic TOTP sign-in code
5. Volunteer scanning flow
6. Admin moderation dashboard

> If network issues occur, **local caching** allows requests to sync later.

---

## Theme 8: Cross-Cultural & Multilingual Design

### Q10: Why is the interface English-first?

**A:** Most international students are already comfortable with English. An **English-first interface** lowers participation barriers while still supporting **multilingual expansion** in the future (i18n-ready architecture). The goal is **inclusion and accessibility** for all students regardless of their Chinese proficiency.

---

### Q16: What user data do you store?

**A:** We only store:

- **Registration records** (which events, when, what track)
- **Attendance history** (check-in timestamps, verification method)
- **Basic authentication information** (name, student ID, email)

Sensitive information is **minimized** and protected through **permission-based access control**. We follow the principle of **data minimization**.

---

## Judge Question Theme Map

| # | Topic | Slides |
|---|-------|--------|
| 1 | Core Innovation | 5–6 |
| 2 | Registration Fairness | 7 |
| 3 | TOTP Check-in | 8 |
| 4 | AI Moderation | 8 |
| 5 | Real-world Validation | 20 |
| 6 | WeChat Comparison | 5–6 |
| 7 | Scalability | 11 |
| 8 | Data Security | 11 |
| 9 | Demo Flow | 13–19 |
| 10 | Multilingual Design | 5–6 |
| 11 | Concurrency | 7–8 |
| 12 | Anti-Abuse | 8 |
| 13 | FastAPI Choice | 11 |
| 14 | React Native Choice | 11 |
| 15 | Lottery vs Algorithm | 7 |
| 16 | Data Retention | 8 |
| 17 | AI Limitations | 8 |
| 18 | Offline Handling | 8 |
| 19 | Volunteer Verification | 8 |
| 20 | Gamification | 9 |
| 21 | Architecture Slide | 11 |
| 22 | Deployment | 11 |
| 23 | Screenshot Cheating | 8 |
| 24 | Future Plans | 21–22 |
| 25 | University Adoption | 21–22 |
