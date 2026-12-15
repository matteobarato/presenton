# AI usage ledger (per-user cost history) — design

Date: 2026-12-15 · Status: draft for review · Plan: `docs/superpowers/plans/2026-12-15-ai-usage-ledger.md`

## Intent

Record every paid call the backend makes to an external AI provider, per user and per kind of work, with the units
consumed (tokens, images, characters, seconds) and its cost. This history is the base for a later prepaid wallet that
users top up and that is debited by usage. The wallet itself is not part of this phase.

## Decisions already taken

- **In the backend, no gateway.** One module inside the FastAPI backend, no LiteLLM/Bifrost container. Reasons:
  neither gateway supports HeyGen, Vertex TTS cost support is unclear, the future wallet needs atomic debits in the
  same database as users and jobs, and a second service adds a contract, internal auth and split logs for no gain.
- **Provider-agnostic.** OpenRouter is only the development setup. Production may call Google Vertex (LLM, images,
  TTS) and HeyGen directly. Cost therefore comes from a price list × units; a cost reported by the provider (OpenRouter
  `usage.cost`) wins when present.
- **Kinds:** `import`, `slide`, `animation`, `image`, `notes`, `voice`, `avatar`, `chat`. Outline, web-search query,
  structure, slide content/edit, and the whole template pipeline (layouts, theme, presenter planner/designer/reviewer)
  are `slide`. Only the chat assistant is `chat`.
- **Real cost and user price are both stored:** `price = cost × (1 + markup)`.
- **Failed jobs are charged.** Every provider call that the provider bills is recorded, whatever happens to the job
  afterwards (schema retries, a deck that fails at slide 7, an avatar whose download fails).
- **Simposio Cloud proxy is ignored** (legacy from Presenton, to be removed).

## Goals

- One append-only row per billed provider call: owner, presentation, kind, provider, model, units, cost, price.
- Every paid channel is covered: LLM (llmai), image generation, TTS, avatar video, external web search.
- Attribution needs no new parameters through the call chain.
- Costs are exact integers; a missing price never breaks the user's request and is visible.
- A report script that sums cost by provider/model/month, to reconcile with provider invoices (GCP billing export,
  HeyGen, OpenRouter) and calibrate the price list.

## Non-goals

- Wallet, balance, top-ups, holds, blocking requests for lack of credit (next phase).
- Any UI or public API to read usage (next phase, with the wallet).
- Admin editing of prices or markup at runtime.
- New providers (direct HeyGen client, Vertex images). They will call the same recording helper when they are added.
- Smart presentations: no smart-specific work. Their LLM calls are metered by the client wrapper like any other call.
- `servers/nextjs`, mem0 (no paid calls: `infer=False`, local fastembed), free stock images (Pexels, Pixabay),
  self-hosted ComfyUI / Open WebUI / SearXNG.

## Anti-goals

- A billed call with no row (silent under-charging).
- A row counted twice (a retry wrapper and the client both recording).
- A recording failure that fails or slows the user's request.

## Design

### Data: `ai_usage_event` (SQLModel, Alembic migration)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `created_at` | timestamptz, indexed | |
| `owner_id` | UUID, FK `user.id` `ON DELETE SET NULL`, nullable, indexed | `get_current_owner_id()`; null in auth-disabled mode |
| `presentation_id` | UUID, nullable, indexed, **no FK** | history survives deleting the deck |
| `kind` | string(16) | `UsageKind` enum value, or `unscoped` (see below) |
| `channel` | string(16) | `llm`, `image`, `tts`, `avatar`, `web_search` |
| `provider` | string(32) | e.g. `openrouter`, `vertex`, `openai`, `google`, `tavily` |
| `model` | string(128) | as sent to the provider |
| `external_id` | string(128), nullable | provider generation/job id, for reconciliation |
| `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens` | int, nullable | |
| `images`, `characters`, `audio_ms`, `video_ms`, `requests` | int, nullable | |
| `usage_details` | JSON, nullable | raw provider usage, for debugging |
| `cost_nano_usd` | bigint, nullable | null = unpriced |
| `cost_source` | string(16) | `provider`, `price_list`, `unpriced` |
| `price_list_version` | string(32), nullable | version used when `cost_source = price_list` |
| `markup_bps` | int | markup applied, basis points |
| `price_nano_usd` | bigint, nullable | `ceil(cost × (10000 + markup_bps) / 10000)` |

Amounts are nano-USD (1e-9) integers: a 10-token call at $0.10/M is 1 nano-USD, so nothing rounds to zero, and
bigint holds ~$9 billion. Ceil rounding, never floor. Composite index `(owner_id, created_at)` for the wallet's
"usage of user X in a period" query. The migration follows the existing style (skip if the table exists) and runs on
SQLite and Postgres.

### Price list: code, versioned in git (`constants/ai_pricing.py`)

A dict keyed by `(provider, model)` → USD per unit as `Decimal` strings, one entry per unit the provider bills
(`input_tokens`, `cached_input_tokens`, `output_tokens`, `images`, `characters`, `audio_ms`, `video_ms`, `requests`),
plus `PRICE_LIST_VERSION`. `compute_cost(provider, model, units) -> (nano_usd | None, version)` multiplies each unit
present by its price; reasoning tokens are billed as output tokens (as all current providers do) unless the entry
prices them separately.

Change from what was proposed in chat: prices live in a file, not a DB table. Each event already stores its cost and
the list version, so history never changes when prices do; a DB table only pays off with a runtime admin UI, which
comes with the wallet. A price change is a commit and a deploy.

Markup: `AI_USAGE_MARKUP_PERCENT` env (default `0`), read at record time and stored per row in `markup_bps`.

Unpriced (no entry for that provider/model, and no provider cost): the row is written with `cost_source=unpriced` and
null amounts, and a warning is logged once per provider/model per process. The report script lists them.

### Attribution: `usage_scope`

- Owner: the existing `get_current_owner_id()` contextvar (set by `SessionAuthMiddleware` and re-set by every
  background-task runner).
- Kind and presentation: a new contextvar set with `with usage_scope(kind, presentation_id=None):`. Innermost kind
  wins; a scope without `presentation_id` inherits the outer one. Example: video export (scope `slide`, deck id)
  triggers TTS (`voice`) and animation planning (`animation`); a chat tool generating an image records `image`.
- Context reaches threads and tasks already: `asyncio.to_thread`/`create_task`/`gather` copy context, and the
  template pipeline uses `copy_context()` explicitly.
- A call with no scope is recorded as kind `unscoped` and logged; a test-time sweep and the report make gaps visible.

### Writing rows: `UsageRecorder`

`record_usage(channel, provider, model, units, *, provider_cost_usd=None, external_id=None, details=None)` is sync,
thread-safe and never raises. It snapshots owner/kind/presentation from the current context, computes cost and price,
and hands the row to a single writer: an `asyncio.Queue` drained by one task started in `app_lifespan`, which inserts
in small batches with its own session. Calls from worker threads enqueue with `loop.call_soon_threadsafe`. On shutdown
the lifespan drains the queue before `dispose_engines()`. Write errors are logged with the full row, never raised.

Why not insert inline: half of the LLM calls are sync `client.generate` in threads (template pipeline, chat tools),
which cannot use the async session; one writer serves both worlds and keeps recording off the request path. Risk:
rows queued at the moment of a hard crash are lost (milliseconds' worth). Acceptable for history; the wallet phase
will debit synchronously for its holds.

### Recording points (one per channel)

1. **LLM — metered client.** New `utils/llm_client.py:get_llm_client(config)` returns a thin wrapper around the llmai
   client whose `generate(**kwargs)` records once per provider response: for non-streamed calls from `response.usage`,
   for streamed calls when the `ResponseStreamCompletionChunk` passes through. Provider = configured LLM provider,
   model = `kwargs["model"]`; tokens from `ResponseUsage` (cached tokens from `details`), provider cost from
   `details["cost"]` when present (OpenRouter). A call that passes `WebSearchTool` also records `requests=1` so the
   tool fee can be priced. All `llmai.get_client(...)` call sites (18 files) switch to `get_llm_client`; a test
   forbids `llmai.get_client` outside `utils/llm_client.py`. Recording in the client (not in `stream_generate_events`)
   covers the sync callers too and makes every schema/rate-limit retry a separate billed row, never a double one.
2. **Images.** `ImageGenerationService` paid methods (`generate_image_openai`, `_generate_image_google`,
   `generate_image_openai_compatible`, `_generate_openai_compatible_image_via_chat`) record `images=1` plus tokens
   and provider cost when the response has them (gpt-image `usage`, Gemini `usage_metadata`, OpenRouter `usage.cost`).
3. **TTS.** `synthesize_speech` (`services/speaker_note_tts_service.py`) records once per successful synthesis:
   `characters=len(input_text)` (after `clip_tts_input`), `audio_ms` from the returned audio, tokens when the
   transport returns them (Vertex `usage_metadata`, chat-audio `usage`). Covers voice samples and retries.
4. **Avatar.** `slide_avatar_generation` records when the provider reports the job complete: `video_ms` = duration of
   the narration audio sent at submit (known before the call, and what drives the billed length), `external_id` = job
   id, provider cost if the status response carries it. Recording at completion, not at save, charges a job whose
   download or storage fails afterwards.
5. **External web search.** `search_web` (`utils/web_search.py`) records `requests=1` per paid backend call (Tavily,
   Exa, Brave, Serper); SearXNG is skipped.

### Scopes (where `usage_scope` is set)

Set in the function that owns the work, so every entrypoint that reaches it is covered:

| Kind | Where |
|---|---|
| `slide` | presentation generate/stream/prepare/regenerate/add-presenter-slides/video-export endpoints and runners; outline stream; `/slide/edit`; template endpoints and `_run_create_template_task` |
| `import` | `build_imported_deck` (pptx import) |
| `notes` | `generate_speaker_notes`, `translate_speaker_notes`, `align_speaker_script`, `_prepare_guided_video_notes` |
| `animation` | `generate_slide_animations` |
| `image` | `ImageGenerationService.generate_image` |
| `voice` | `synthesize_speech` |
| `avatar` | `run_avatar_generation_task` |
| `chat` | chat endpoints (`/chat/message`, `/chat/message/stream`) |

`presentation_id` is set where the deck id is known (endpoints taking `{id}`, runners, `build_imported_deck`).

### Reconciliation (`scripts/ai_usage_report.py`)

`python scripts/ai_usage_report.py --month 2026-12 [--by provider|model|kind|owner]`: totals of units, cost and price,
plus counts of `unscoped` and `unpriced` rows. Monthly, compare provider/model totals with the invoices; a gap above
a few percent means a wrong price entry or a missing recording point.

## Verification before building

The OpenRouter responses decide which channels get a provider cost. One real call per channel, logging the raw
response: chat completion (streamed and not), image via `images.generate` and via chat, `/audio/speech` (headers:
generation id?), avatar job status. Where no cost comes back, `GET /api/v1/generation?id=` is **not** used (extra call
per event, OpenRouter-only); the price list covers it.

## Risks

- Price list drift: mitigated by monthly reconciliation and by provider cost where available.
- A new paid call added later without going through the metered client or `record_usage`: the `llmai.get_client`
  guard test covers LLM; other channels rely on review.
- Native web-search tool fees on Vertex (grounding) are priced per request from the list; check against the bill.
