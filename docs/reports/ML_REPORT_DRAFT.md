# Machine Learning Course Report — Living Draft

**Working title:** Evaluating Tool-Grounded LLM Assistance for Activity-Group Questions and Human Escalation  
**Status:** FUTURE PHASE / NOT IMPLEMENTED / NOT EVALUATED.  
**Instructor:** approved LLM-agent engineering as a report topic (user confirmation). Deadline, report template and other requirements **to be verified**.  
**Dependency:** stable Campusly activity-room messaging and permission-aware read APIs. Do not block the Dec 8 Cloud report.

## 1. Introduction — Initial research direction

Activity-group participants often ask repeated questions about eligibility, schedules, attendance and certificates. An assistant grounded in official activity records could answer routine questions while escalating uncertainty to organizers. The central question is whether tool-grounded access improves reliable answers and reduces harmful guesses compared with static FAQs and an LLM without live data.

## 2. Research Questions / Hypotheses — PROPOSED

- How does answer correctness vary among deterministic FAQ matching, a prompt-only LLM and an authorized tool-grounded LLM?
- Does a clear abstention/escalation policy reduce confidently incorrect answers without flooding organizers?
- What latency and per-question cost does each approach incur?

## 3. Related Work — PENDING verified references

Define tool calling, grounding/retrieval, uncertainty handling, evaluation of LLM output and human escalation. Collect peer-reviewed and official sources; cite exact contributions.

## 4. Dataset & Baselines — PENDING

Proposed development/held-out split using synthetic or approved anonymized activity questions, with ground truth and permission constraints. Conditions M0/M1/M2 in `docs/engineering/RESEARCH_PROTOCOL.md`.

## 5. Agent Implementation — PENDING

Record model/version, prompts, tool schemas, permission boundaries, event processing, refusal/abstention, escalation, token usage and logging/privacy design. Agent never writes directly to business database tables.

## 6. Evaluation Methodology — PENDING

Measure correctness, groundedness, hallucinations, abstention, escalation precision/recall, privacy leakage, latency, and cost; define ground truth and grading procedure. Version all prompts and test cases.

## 7. Results — NOT MEASURED

| Method | Cases | Correctness | Escalation precision | Escalation recall | p95 latency | Cost/question |
|---|---:|---:|---:|---:|---:|---:|
| M0: FAQ | — | — | — | — | — | — |
| M1: LLM static | — | — | — | — | — | — |
| M2: LLM + tools | — | — | — | — | — | — |

## 8. Error Analysis, Limitations & Conclusions — PENDING

Explain failed examples, missing data, prompt injection, misrouting, task variability, limitations of synthetic cases, and only actual conclusions.

## References & Student Review — PENDING

Student verifies every reported result and can explain tool calls, baseline design, ground-truth labels, and reasons for escalation or abstention before finalizing.
