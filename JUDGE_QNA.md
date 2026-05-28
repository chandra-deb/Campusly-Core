# Judge Interview Q&A — 江苏省大学生计算机设计大赛

## Core Innovation

**Q1: What is your project's core innovation compared to existing event apps?**

> Our focus is not simply event management, but fair participation and cross-cultural accessibility. Unlike traditional event publishing systems, we designed:
> - a fairness-oriented smart registration mechanism
> - multilingual participation support
> - secure dynamic attendance verification
>
> We aim to improve real participation quality, not just activity publishing.

**Q6: Why not simply use WeChat groups?**

> WeChat groups are fragmented and difficult to manage at scale. Problems include:
> - lost notifications
> - unfair registration
> - no reliable attendance tracking
> - no centralized statistics
>
> Our platform provides a complete end-to-end ecosystem: publishing → registration → attendance → analytics → moderation.

**Q10: Why is the interface English-first?**

> Most international students are already comfortable with English. An English-first interface lowers participation barriers while still supporting multilingual expansion in the future.

---

## Fairness & Registration Algorithm

**Q2: How does your fair registration algorithm work?**

> Requests first enter a Redis queue. The system combines:
> - timestamp ordering
> - user participation history
> - dynamic priority weighting
>
> Redis atomic operations ensure concurrency safety and prevent overbooking. This allows users with slower internet connections to still have a fair chance.

**Q11: What happens if many students register simultaneously?**

> Redis atomic operations ensure:
> - no overbooking
> - concurrency-safe slot allocation
> - consistent queue handling
>
> The system also uses optimistic locking and retry mechanisms.

**Q15: Why not use a lottery system for fairness?**

> Pure lottery systems reduce transparency and predictability. Our hybrid mechanism balances:
> - time priority
> - fairness weighting
> - explainability
>
> This creates a better user experience while still maintaining fairness.

**Q12: How do you prevent fake accounts?**

> We require school email verification and administrator approval. Users with repeated abuse patterns (e.g., fake registrations or excessive withdrawals) may receive lower participation priority in future events.

---

## Check-in & Anti-Cheating Design

**Q3: Why use TOTP instead of a fixed QR code?**

> Static QR codes can easily be screenshotted or forwarded. TOTP generates a time-based one-time code that refreshes every 30 seconds. This significantly reduces:
> - proxy sign-ins
> - replay attacks
> - fake attendance
>
> Even if someone screenshots the code, it quickly expires.

**Q23: Can users cheat by screenshotting the TOTP code?**

> No, because:
> - the code expires every 30 seconds
> - only one successful validation is allowed
> - volunteers verify attendance in real time
>
> A screenshot quickly becomes invalid.

**Q19: What role do volunteers play?**

> Volunteers help:
> - verify student identity
> - monitor suspicious behavior
> - assist during check-in
> - supervise attendance validation
>
> Human supervision adds another layer of reliability.

---

## AI Moderation Module

**Q4: What does the AI moderation system actually do?**

> The AI moderation system is designed as an assistant tool, not a fully autonomous reviewer. It helps with:
> - offensive content detection
> - duplicate content detection
> - spam filtering
> - suspicious image identification
>
> Final approval is still handled manually to ensure reliability and avoid false positives.

**Q17: What are the limitations of your AI moderation?**

> The AI is not perfect and may occasionally produce false positives or false negatives. That is why:
> - human review remains mandatory
> - moderation thresholds are adjustable
> - continuous improvement is planned through future training data

---

## Technical Architecture & Scalability

**Q7: How scalable is your system?**

> The system uses:
> - FastAPI for asynchronous high-performance APIs
> - Redis for high-speed in-memory operations
> - PostgreSQL for persistence
>
> Under concurrency testing, the system handled hundreds of simultaneous requests with millisecond-level response times. The architecture can also scale horizontally using multiple backend instances.

**Q13: Why FastAPI instead of Spring Boot or Node.js?**

> FastAPI provides:
> - excellent async support
> - high performance
> - rapid development speed
> - lightweight deployment
>
> For a student team, it offered the best balance between scalability and development efficiency.

**Q14: Why React Native for frontend?**

> React Native allows us to maintain a single codebase for both Android and iOS, reducing development and maintenance costs. Since our app does not require heavy graphics rendering, React Native provides more than enough performance.

**Q8: How do you ensure data security and privacy?**

> We use:
> - salted password hashing
> - HTTPS encryption
> - JWT authentication
> - permission-based access control
>
> We only collect necessary user information and follow the principle of minimal data exposure.

**Q16: What user data do you store?**

> We only store:
> - registration records
> - attendance history
> - basic authentication information
>
> Sensitive information is minimized and protected through permission-based access control.

**Q21: Which slide contains your architecture diagram?**

> The architecture overview is shown on Slide 11. It demonstrates:
> - React Native frontend
> - FastAPI backend
> - Redis caching
> - PostgreSQL database structure

**Q22: How would you deploy this system in a large university?**

> The backend is containerized using Docker and can be deployed on:
> - university servers
> - cloud platforms such as Alibaba Cloud or Huawei Cloud
>
> Redis and PostgreSQL can also run in high-availability configurations.

---

## User Validation & Real-World Deployment

**Q5: How did you validate user demand?**

> We tested the system during real student events such as:
> - programming competitions
> - movie nights
> - debate events
>
> Results showed:
> - check-in time reduced from 1–3 minutes to under 30 seconds
> - organizers saved significant manual effort
> - international students were more willing to participate due to the multilingual interface

**Q9: Can you demonstrate the registration and check-in process?**

> (Live demo) Demonstrate:
> - User registration
> - Event browsing
> - Event registration
> - Dynamic TOTP sign-in
> - Admin moderation dashboard
>
> If network issues occur, local caching allows requests to sync later.

**Q18: What if the network fails during sign-in?**

> The app temporarily caches sign-in data locally and automatically syncs when connectivity returns. Offline fallback workflows are also prepared for emergencies.

---

## Gamification

**Q20: How does gamification improve participation?**

> The stamp collection and achievement system encourages long-term engagement. Students can:
> - collect event badges
> - unlock achievements
> - build participation history
>
> This creates stronger motivation and retention.

---

## Future Plans & University Adoption

**Q24: What are your future plans?**

> Future plans include:
> - campus SSO integration
> - multi-university event sharing
> - accessibility improvements
> - additional language support
> - advanced analytics dashboards

**Q25: Why should universities adopt this system?**

> Because it is specifically designed for campus environments. It improves:
> - participation fairness
> - event management efficiency
> - attendance reliability
> - international student inclusion
>
> The system supports modern digital campus initiatives while remaining lightweight and cost-effective.

---

## Slide Reference Map

| # | Topic | Related Slides |
|---|-------|---------------|
| 1 | Core Innovation | Slides 5–6 |
| 2 | Registration Fairness | Slide 7 |
| 3 | TOTP Check-in | Slide 8 |
| 4 | AI Moderation | Slide 8 |
| 5 | Real-world Validation | Slide 20 |
| 6 | WeChat Comparison | Slides 5–6 |
| 7 | Scalability | Slide 11 |
| 8 | Data Security | Slide 11 |
| 9 | Demo Flow | Slides 13–19 |
| 10 | Multilingual Design | Slides 5–6 |
| 11 | Concurrency | Slides 7–8 |
| 12 | Anti-Abuse | Slide 8 |
| 13 | FastAPI Choice | Slide 11 |
| 14 | React Native Choice | Slide 11 |
| 15 | Lottery vs Algorithm | Slide 7 |
| 16 | Data Retention | Slide 8 |
| 17 | AI Limitations | Slide 8 |
| 18 | Offline Handling | Slide 8 |
| 19 | Volunteer Verification | Slide 8 |
| 20 | Gamification | Slide 9 |
| 21 | Architecture Slide | Slide 11 |
| 22 | Deployment | Slide 11 |
| 23 | Screenshot Cheating | Slide 8 |
| 24 | Future Plans | Slides 21–22 |
| 25 | University Adoption | Slides 21–22 |

---

*Prepared for 江苏省大学生计算机设计大赛 interview preparation*
