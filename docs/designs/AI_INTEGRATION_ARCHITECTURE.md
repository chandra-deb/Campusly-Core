# Campusly AI Integration — Architecture Design

*Version 0.3 — 19 November 2026 — design draft*

## Scope of this document

This design answers one question: **how do we structure the code so new AI features are cheap to add later?**

The following are explicitly **out of scope** for this design and are not addressed here:

- Network latency / provider region (China vs elsewhere) — treated as a non-issue.
- Draft/publish feasibility — the backend already supports it.
- Localization / language handling — not needed.
- Heavy safety controls (confirmation flows, audit, rate limits, DLP) — not needed now. The structure still leaves clean seams so these can be added later without restructuring.

## 1. Goal

Create a thin, swappable AI layer that sits **on top of** the existing Campusly service layer. Adding a capability should mean "add one module and register it," never "edit a central switch statement."

### 1.1 First concrete use case (Phase 1)

The first end-to-end scenario is president-only, for the organization the president is in charge of (verified via `require_president_of_org`):

1. **`create_activity_draft`** — the president describes an activity in natural language; the model fills in the fields and the tool creates a **DRAFT** via `ActivityService.create_activity`. Publishing stays an explicit, separate action and is never exposed to the model in Phase 1.
2. **`create_attendance_window`** — the president asks for an attendance window without naming an activity; we resolve the **current activity** server-side and create the window through `AttendanceService.create_window`.

**Definition of "current activity."** It is inferred from activity start **and end** times for `ctx.active_org_id` — never from a model-supplied ID or from the `status` field:

1. Consider the org's activities that have both `start_date` and `end_date` set — drafts without dates are naturally excluded. **The `status` field is not used to decide "current"; start and end times are the only signal.**
2. **Currently happening** takes priority: if `now` falls within `[start_date, end_date]`, pick the activity with the latest `start_date`.
3. Otherwise pick the **most upcoming** activity: smallest `start_date` strictly after `now`.
4. If nothing qualifies (all start times in the past), return a clear "no current or upcoming activity" result and let the model ask the president to specify an activity or create one first.
5. Within the chosen activity, apply the same time-based rule to its sessions (`start_time`/`end_time`) to pick the relevant `session_id` (currently running session, else next upcoming session), because windows are created **per session**, not per activity.
6. If the resolution is ambiguous (e.g. two equally close candidates), require an explicit `activity_id` argument instead of guessing.

The resolver is business logic, so it lives in a **new** service module `app/services/current_activity_service.py` (new code only — existing services are not modified). It composes existing `ActivityService.list_activities` with `ActivitySession` queries via the DB session; all auth/org dependencies (`get_current_user`, `require_president_of_org`, `get_session`) already exist and are reused as-is. A thin read-only tool `get_current_activity` in `tools/activities.py` can expose the same resolver to the model for transparency/debugging.

## 2. Design principles

1. **Services own the logic.** `app/services/` remains the single source of truth. AI tools are thin adapters, never a second business-logic implementation.
2. **Features self-register.** A tool declares itself via a decorator; the registry discovers it. No central list to maintain.
3. **Providers sit behind a protocol.** Swapping an LLM provider is a config change plus, at most, one new adapter module.
4. **One request context.** Authenticated identity and organization scope travel in a single injected object passed to every tool — tools never trust model-supplied IDs.
5. **The orchestrator is feature-agnostic.** The model loop contains no feature-specific branching.
6. **Front-ends are interchangeable.** In-app HTTP is the first front-end; MCP is just another adapter over the same registry later. Zero duplicated logic.
7. **Tool failures are data, not exceptions.** Expected failures (validation, guardrails, not-found, conflict) are returned as tool results with the service's real error message so the model can re-plan or explain; only unexpected errors are logged and turned into a generic message.

## 3. Proposed layout

```
app/ai/
├── __init__.py
├── config.py               # AISettings (pydantic-settings), feature flags
├── context.py              # AIRequestContext definition
├── tools/
│   ├── __init__.py         # re-exports registry + decorators
│   ├── base.py             # Tool protocol, ToolResult, register decorator
│   ├── registry.py         # ToolRegistry: register / specs_for / execute
│   ├── activities.py       # list_activities, get_activity, get_current_activity
│   ├── attendance.py       # create_attendance_window
│   ├── registrations.py    # get_registration_summary
│   └── drafts.py           # create_activity_draft
├── providers/
│   ├── __init__.py
│   ├── base.py             # LLMProvider protocol, ModelResponse, ToolCall
│   ├── openai_compat.py    # OpenAI-compatible Chat Completions adapter
│   └── factory.py          # builds a provider from AISettings
├── orchestrator.py         # conversation loop + tool dispatch
├── api/
│   ├── __init__.py
│   └── routes.py           # POST /ai/chat (text + client-supplied history)
└── mcp/                    # LATER: remote MCP adapter over the same registry
    └── server.py

app/services/current_activity_service.py   # NEW: resolves "current activity/session" for an org
```

New code only. Existing routers and services are not modified. The one new service module composes existing service methods; it does not change them.

## 4. Core interfaces

### 4.1 Request context — `app/ai/context.py`

```python
@dataclass(frozen=True)
class AIRequestContext:
    user_id: str                 # User.id is a UUID *string* — matches Activity.created_by
    active_org_id: int           # verified server-side; never taken from model arguments
    roles: frozenset[str]        # roles verified for active_org_id only
    session: AsyncSession        # one unit of work shared by every tool in the request
    request_id: str = field(default_factory=lambda: uuid4().hex)

    @classmethod
    async def from_request(
        cls,
        org_id: int,             # query param ?org_id=... on POST /ai/chat
        user: Annotated[User, Depends(get_current_user)],
        president: Annotated[
            tuple[Student, OrganizationRole, Organization],
            Depends(require_president_of_org),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
    ) -> "AIRequestContext":
        student, role, org = president
        return cls(
            user_id=user.id,
            active_org_id=org.id,
            roles=frozenset({role.role.value}),
            session=session,
        )
```

Built with FastAPI dependency injection from the existing `get_current_user`
([auth.py:24](/home/chandra/Projects/CAMS/app/api/dependencies/auth.py:24)),
`require_president_of_org`
([auth.py:326](/home/chandra/Projects/CAMS/app/api/dependencies/auth.py:326)),
and `get_session`
([core.py:13](/home/chandra/Projects/CAMS/app/api/dependencies/core.py:13)).
Note: `require_president_of_org` takes `org_id` as a parameter, so `POST /ai/chat`
must accept it as a query parameter (`?org_id=...`) for FastAPI to resolve the
dependency; this is the only org identifier we trust. The context carries the
DB session so all tools share one transaction. If multi-org roles are needed
later, replace `roles` with an org→roles mapping — populated from verified
dependencies, never from model input. Every tool receives this context as its
only ambient input.

### 4.2 Tool contract and registry — `app/ai/tools/base.py`, `registry.py`

```python
class ToolResult(BaseModel):
    data: Any | None = None            # JSON-safe dicts only — see below
    error: str | None = None           # message fed back to the model
    expected: bool = False             # True = validation/guardrail failure (model can re-plan)

class Tool(Protocol):
    name: str
    description: str
    input_schema: type[BaseModel]
    required_roles: frozenset[str] = frozenset()   # checked against ctx.roles

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult: ...
```

`data` must be JSON-safe: tools return `dict`s built from existing response
schemas (`ActivityResponse`, `AttendanceWindowResponse`) — never raw SQLModel
objects, which do not serialize cleanly into model messages and can detach from
the session.

`base.py` holds only the protocol and shared schemas. The registry singleton and
decorator live in `registry.py`:

```python
# app/ai/tools/registry.py
registry = ToolRegistry()

def register(cls):                 # decorator: registry.register(cls); return cls
    registry.register(cls)
    return cls
```

`execute()` is the single choke point for authorization and error translation:

```python
class ToolRegistry:
    def register(self, tool: type[Tool]) -> None: ...
    def specs_for(self, ctx: AIRequestContext) -> list[ToolSpec]:
        """Tool descriptions/schemas to advertise to the model (allow-list filtered)."""

    async def execute(self, name: str, raw_args: dict, ctx: AIRequestContext) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(error=f"Unknown tool: {name}", expected=True)
        try:
            args = tool.input_schema.model_validate(raw_args)     # typed validation
        except PydanticValidationError as exc:
            return ToolResult(error=f"Invalid arguments: {exc}", expected=True)
        if tool.required_roles - ctx.roles:
            return ToolResult(error="Not authorized for this organization", expected=True)
        try:
            return await tool.run(args, ctx)
        except CAMSException as exc:             # ValidationError, ConflictError, NotFoundError...
            return ToolResult(error=str(exc), expected=True)   # real message, so model can re-plan
        except Exception:
            logger.exception("Unexpected failure in tool %s", name)
            return ToolResult(error="Internal tool error", expected=False)
```

Concrete Phase 1 tools remain tiny and delegate to real services. Note the exact
service signatures: `org_id` lives *inside* `ActivityCreateRequest`, and
`created_by_user_id` is a string.

```python
# app/ai/tools/drafts.py
class CreateActivityDraftInput(BaseModel):
    # mirrors ActivityCreateRequest fields the model is allowed to fill;
    # org_id is injected from ctx, never accepted from the model
    title: str
    type: ActivityType
    description: str | None = None
    max_participants: int | None = None
    registration_open: datetime | None = None
    registration_close: datetime | None = None
    # ... remaining fields from app/schemas/activity.py

@register
class CreateActivityDraft:
    name = "create_activity_draft"
    description = "Create an unpublished activity draft for the president's organization."
    input_schema = CreateActivityDraftInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args, ctx):
        try:
            request = ActivityCreateRequest(
                **args.model_dump(),
                org_id=ctx.active_org_id,
            )
        except PydanticValidationError as exc:
            return ToolResult(error=f"Invalid activity fields: {exc}", expected=True)
        draft = await ActivityService.create_activity(
            session=ctx.session,
            request=request,
            created_by_user_id=ctx.user_id,
        )
        return ToolResult(data=ActivityResponse.model_validate(draft).model_dump())
```

```python
# app/ai/tools/attendance.py
# Inherit the real request schema so its live/scheduled consistency validator
# runs during registry validation (errors become ToolResult(expected=True)).
class CreateAttendanceWindowInput(AttendanceWindowCreateRequest):
    activity_id: int | None = None               # optional override; default = resolved current activity

@register
class CreateAttendanceWindow:
    name = "create_attendance_window"
    description = "Create a QR attendance window for the current/upcoming activity and session."
    input_schema = CreateAttendanceWindowInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args, ctx):
        activity, session = await CurrentActivityService.resolve_for_org(
            ctx.session, org_id=ctx.active_org_id,
            activity_id=args.activity_id, now=datetime.now(timezone.utc),
        )
        if activity is None:
            return ToolResult(error="No current or upcoming activity found; specify activity_id.",
                              expected=True)
        window = await AttendanceService.create_window(
            session=ctx.session,
            session_id=session.id,
            request=AttendanceWindowCreateRequest(**args.model_dump(exclude={"activity_id"})),
        )
        return ToolResult(data=AttendanceWindowResponse.model_validate(window).model_dump())
```

The "current activity" resolver returns the activity **and** the relevant session
so window guardrails (window within session bounds, no overlap, `is_live` vs
scheduled times) can be enforced by the service as usual. Its validation
messages are real `CAMSException` messages and flow back to the model via
`ToolResult.expected`.

Registration happens by importing the tool modules once at startup
(`app/ai/tools/__init__.py`), so adding a tool requires no registry edit.

### 4.3 Provider protocol — `app/ai/providers/base.py`

```python
class LLMProvider(Protocol):
    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolSpec],
    ) -> ModelResponse: ...

@dataclass
class ModelResponse:
    text: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
```

`openai_compat.py` implements this using the OpenAI-compatible Chat
Completions interface. `factory.py` selects it from config:

```python
def build_provider(settings: AISettings) -> LLMProvider:
    return OpenAICompatProvider(
        base_url=settings.AI_BASE_URL,
        api_key=settings.AI_API_KEY,
        model=settings.AI_MODEL,
        timeout=settings.AI_TIMEOUT_SECONDS,
    )
```

A new provider = one new module implementing `LLMProvider` + one factory branch.
Business logic never sees provider details.

### 4.4 Orchestrator — `app/ai/orchestrator.py`

```python
async def handle(text: str, ctx: AIRequestContext, history: list[Message] | None = None) -> str:
    # history is supplied by the front-end for Phase 1 (see §4.5); the server
    # stores no conversation state.
    messages = [system_prompt(ctx), *(history or []), user_message(text)]

    for _ in range(settings.AI_MAX_ITERATIONS):
        response = await provider.chat(messages, registry.specs_for(ctx))

        if not response.tool_calls:
            return response.text or ""

        for call in response.tool_calls:
            result = await registry.execute(call.name, call.arguments, ctx)
            messages.append(tool_result_message(call.id, result))

    return "Unable to complete the request."
```

No feature names appear here. New tools flow through automatically because
`registry.specs_for(ctx)` is dynamic. Every `ToolResult` — including failures —
is appended as a tool-result message so the model sees the real validation or
guardrail message and can re-plan (e.g. shorten a window, pick another session).
Unexpected errors are logged in the registry and returned to the model as a
generic message; they are never swallowed silently.

### 4.5 Conversation state — Phase 1: client-managed

For the first release the server is **stateless**: the UniApp chat interface
sends the whole message history with every request. No conversation tables,
no `conversation_id`, no message persistence.

`POST /ai/chat?org_id=...` body:

```python
class ChatRequest(BaseModel):
    text: str                      # the new user message
    history: list[Message] = []    # all prior turns from the chat UI
```

The route passes `history` to `orchestrator.handle()`, which prepends a freshly
generated system prompt, replays the supplied messages, appends the new user
message, and runs the loop. `AIRequestContext.request_id` is carried for future
dedupe but is unused for now.

**Client contract (must hold for this to work):**

- Send the full prior history, not a summary — including `assistant` messages
  with `tool_calls` and the matching `tool` result messages with their
  `tool_call_id`s. Dropping those pairs makes the model re-issue mutations.
- Keep the transcript ordered and reasonably small (trim the oldest turns on
  the client if it grows).
- Treat tool-role messages as server-owned data: display them, but do not
  invent or edit them.

**Accepted risks for Phase 1:** the client can forge tool-result messages;
there is no continuity across devices or after reinstall; long histories grow
until the client trims them; a double-submitted request can run a mutating tool
twice. These are acceptable for the initial trusted organizer chat — they are
not ignored, just deferred to the list below.

**Cheap seams to keep now** (so the upgrade is additive, not a rewrite):

1. History is already an `orchestrator.handle()` parameter — the loop does not
   decide where it comes from.
2. Tool results stay JSON-safe (`model_dump()`), so a turn can be persisted
   with `json.dumps` later without serialization work.
3. `request_id` is already in `AIRequestContext` — it becomes the dedupe /
   idempotency key later.

**Deferred to a later phase (do NOT build now):**

- Server-side turn log: `AiConversation` + `AiMessage` tables scoped by
  `user_id` **and** `org_id`, so the server becomes the authoritative ledger
  and client-supplied tool messages can be ignored/rebuilt.
- Compact tool results in history: persist references such as
  `{"type": "activity", "id": 42, "status": "DRAFT"}` instead of full response
  objects, to avoid burning context window.
- Bounded history window with token budgeting, and clearing/deleting old
  conversations.
- Re-checking roles/org on resumed conversations. (The system prompt is already
  regenerated from live `ctx` each turn — never persist it.)
- `request_id`-based dedupe at the route and idempotency keys for mutating
  tools in `registry.execute()`.
- Cross-device continuity via `GET /ai/conversations` /
  `GET /ai/conversations/{id}/messages`.

## 5. Data flow

```
UniApp (organizer chat) — keeps full message history locally
   │  POST /ai/chat?org_id=...   {text, history}
   ▼
FastAPI route ── DI ──▶ AIRequestContext (user + verified org + DB session)
   │
   ▼
orchestrator.handle(text, ctx, history)
   │  system prompt regenerated from ctx + client history + new user message
   │  provider.chat(messages, tool_specs) ──▶ LLM
   │  ◀── tool_calls
   │
   ▼
registry.execute(name, args, ctx) ──▶ tool.run() ──▶ app/services/* ──▶ DB
   │                                   (current activity resolved by time via
   │                                    CurrentActivityService for window tools)
   │  ◀── ToolResult (data or expected/internal error)
   ▼
tool result appended to messages ──▶ next model turn ──▶ final text response
```

The MCP adapter added later plugs into the same `registry.execute()` path; it
does not re-implement tool logic.

## 6. Configuration — `app/ai/config.py`

Follow the existing `pydantic-settings` pattern in `app/core/config.py`. That
settings class uses **no** `env_prefix` — field names are the env var names. Do
not add `env_prefix="AI_"` here: with fields already named `AI_*` it would
produce `AI_AI_PROVIDER`, etc.

```python
class AISettings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=True, extra="ignore")

    AI_PROVIDER: Literal["openai_compat"] = "openai_compat"
    AI_BASE_URL: str = ""
    AI_API_KEY: str = ""
    AI_MODEL: str = ""
    AI_TIMEOUT_SECONDS: int = 30
    AI_MAX_ITERATIONS: int = 5
    AI_ENABLED_TOOLS: list[str] = []   # empty = all; otherwise allow-list
```

`AI_ENABLED_TOOLS` from the environment must be JSON (e.g.
`AI_ENABLED_TOOLS='["list_activities","create_activity_draft"]'`) — document this
in the `.env` example. Provider credentials stay server-side and are never
returned to clients.

## 7. Extension guide

| Future change | Files to touch |
| --- | --- |
| Add a tool (reporting, attendance, voice-derived intents) | New file in `tools/` with `@register` + its module imported in `tools/__init__.py` |
| Change how "current activity" is resolved | `app/services/current_activity_service.py` only (time-based rule in one place) |
| Add an LLM provider | New file in `providers/` implementing `LLMProvider` + factory branch + config literal |
| Expose over MCP | `mcp/server.py` maps registry specs → MCP tools; calls `registry.execute()` |
| Add confirmation / authorization / audit hooks later | `registry.execute()` and `context.py` — single choke points, no tool rewrites |
| Enable/disable features | `AI_ENABLED_TOOLS` config / `specs_for(ctx)` filter |
| Change orchestration strategy | `orchestrator.py` only |
| Move conversation state server-side later | New `AiConversation`/`AiMessage` models + persistence service; `orchestrator.py` already takes `history` as a parameter, so the loop is unchanged |

Error contract: tools may raise `CAMSException` subclasses with real messages;
the registry translates them into `ToolResult(expected=True)`. New tools do not
need their own error handling unless they want to add domain-specific guidance.

## 8. Existing code we build on (plus one new service module)

- `app/services/activity_service.py` — `ActivityService.create_activity` (creates a DRAFT from `ActivityCreateRequest`) and `list_activities`.
- `app/services/attendance_service.py` — `AttendanceService.create_window` (per **session**, with guardrails).
- `app/services/current_activity_service.py` — **new** module resolving current/upcoming activity and session purely from start/end times.
- `app/schemas/activity.py`, `app/schemas/attendance.py` — request/response schemas used as tool input and JSON-safe output.
- `app/api/dependencies/auth.py` — `get_current_user`, `require_president_of_org`; `app/api/dependencies/core.py` — `get_session`.
- `app/models/` — `Activity` (`start_date`/`end_date`), `ActivitySession` (`session_date`, `start_time`, `end_time`), `AttendanceWindow`.
- `app/core/config.py` — settings pattern to mirror in `AISettings`.

Existing routers are large monoliths (e.g. `app/api/endpoints/activities.py`);
the new layer sits above them and leaves them untouched.

## 9. Deliberate non-goals for this scaffold

- No region/network handling, no localization layer.
- No publish tool — drafts are created but publishing stays an explicit user action.
- No confirmation, rate limiting, audit logging, or DLP. The registry/context
  seams exist so these can be introduced later without structural change.
  **Accepted risk:** `create_attendance_window` is externally visible (QR codes
  are shown to students) and mutating. Before exposing this beyond a trusted
  president chat, add at least an audit entry via the registry hook; the current
  draft tool is low-risk because it only creates an unpublished draft.
- **No server-side conversation state** — the client sends the whole history
  each request. No conversation/message tables, no persistence, no dedupe.
  Accepted risks and the deferred upgrade list are in §4.5.
- No MCP server yet — only the seam is reserved.

## 10. Acceptance criteria for the first scaffold

1. `app/ai/` imports cleanly and the app still starts.
2. Tool registry auto-discovers tools from `tools/__init__.py`.
3. A fake/stub `LLMProvider` drives the orchestrator in tests without network calls.
4. The Phase 1 tools run end-to-end through `registry.execute()` with a real test DB session:
   - `list_activities` (read-only),
   - `create_activity_draft` (creates a DRAFT with `org_id` from `ctx`, `created_by` from the verified user),
   - `create_attendance_window` (resolves the current activity/session by time and creates a window).
5. `POST /ai/chat?org_id=...` accepts `{text, history}`, builds an `AIRequestContext` via existing DI (`get_current_user`, `require_president_of_org`, `get_session`), and returns a model response.
6. Adding a second tool requires no edit to the registry, provider, or orchestrator.
7. `CurrentActivityService.resolve_for_org` is tested for: currently happening (now within start/end), most upcoming (smallest future `start_date`), no candidate (all past), and ambiguous tie (requires explicit `activity_id`). The `status` field is never consulted.
8. Tool errors are covered: unknown tool, invalid args, unauthorized role, and a service `ValidationError`/`ConflictError` all return `ToolResult(expected=True)` with a useful message; injected unexpected errors are logged and return `expected=False`.
9. Client-supplied history works with no server-side state: a stub-provider test drives two consecutive requests where the second request replays the first turn's `assistant(tool_calls)` + `tool(result)` messages and reaches the final answer without re-executing the tool. No conversation/message tables exist.

## 11. Implementation status (Phase 1 scaffold)

The scaffold above is implemented. Notes for integrators:

- **Endpoint:** all API routers are mounted under `/api`, so the live route is
  `POST /api/ai/chat?org_id=...` (body `{text, history}`). It returns
  `{response, request_id}`.
- **History message shape:** `{role, content?, tool_calls?, tool_call_id?, name?}`.
  Assistant tool calls use `{id, name, arguments}`; tool results echo the same
  `id` as `tool_call_id` and carry a JSON string in `content`.
- **Config:** `AISettings` in `app/ai/config.py` reads the `AI_*` variables from
  the environment / `.env` (see `.env.example`). No provider is contacted until
  a chat request is made; tests swap in a stub `LLMProvider`.
- **Selected provider:** TokenHub / Tencent Cloud MaaS with
  `AI_BASE_URL=https://tokenhub-intl.tencentcloudmaas.com/v1`,
  `AI_MODEL=deepseek/deepseek-flash`. This is the same wire call the provider's
  `OpenAI(base_url=".../v1", ...)` example makes: POST
  `.../v1/chat/completions` with `Authorization: Bearer <AI_API_KEY>`. The
  adapter uses httpx rather than the `openai` SDK, so no extra dependency is
  needed; `tests/test_ai/test_provider_openai_compat.py` verifies the format.
- **Local Docker networking:** Groq rejects the container's direct IP (HTTP 403).
  The desktop/VPN proxy listens only on `127.0.0.1`, so
  `scripts/start-proxy-relay.sh` exposes it to containers via
  `host.docker.internal:17892` (set as `HTTP(S)_PROXY` in the local `.env`).
  Run that script once per machine reboot; the VPN can stay on.
- **Tests:** `uv run pytest tests/test_ai -q` covers the resolver, registry error
  translation, all Phase 1 tools against a real test DB, the HTTP route via
  existing DI, client-managed history replay, and stub-provider orchestration.

### Speech-to-text: `POST /api/ai/transcribe`

Same `/api` base; auth is `get_current_user` only — any authenticated user,
no president/org scope. Body is `multipart/form-data`:

| Part | Required | Notes |
|---|---|:---:|
| `file` | yes | audio blob; classified by magic bytes, not the `.webm` filename |
| `model` | no | accepted for compatibility; upstream model is pinned to `STT_MODEL` |
| `response_format` | no | accepted but ignored; upstream always forced to `text` |
| `language` | no | forwarded when present |
| `prompt` | no | forwarded, capped at 224 chars |

Success is `200` with `{"transcript": "You have three activities this week."}`.
Errors use the standard CAMS JSON envelope `{"error", "message"}`: `400`
missing/empty/unsupported audio, `413` over the 25 MB cap, `401` invalid session,
`429` upstream rate limit, `502` upstream unreachable/5xx.

Audio is read into memory up to `STT_MAX_AUDIO_BYTES` and forwarded to
`{STT_BASE_URL}/audio/transcriptions` with the server-side `STT_API_KEY`.
Nothing is persisted — Retry simply re-uploads the same bytes as a fresh call.
Coverage lives in `tests/test_ai/test_transcribe.py` and
`tests/test_ai/test_provider_transcribe.py`.

