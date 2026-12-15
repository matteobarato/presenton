# AI Usage Ledger Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every billed call to an external AI provider writes one `ai_usage_event` row with owner, presentation, kind, units, cost and price.

**Architecture:** A `services/ai_usage/` package (scope contextvar, pricing, recorder with a single async writer) plus one recording point per channel: a metered llmai client, the paid image methods, `synthesize_speech`, the avatar job completion, and `search_web`. Kinds are set with `usage_scope` in the functions that own the work.

**Tech Stack:** FastAPI, SQLModel, Alembic (SQLite + Postgres), llmai 0.3.15, pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-ai-usage-ledger-design.md`

**Branch:** `feat/ai-usage-ledger` from `dev`, in its own worktree.

## Global Constraints

- Kinds: `import`, `slide`, `animation`, `image`, `notes`, `voice`, `avatar`, `chat` (+ `unscoped` fallback). Only the chat assistant is `chat`; outline and template pipeline are `slide`.
- Amounts in nano-USD bigint, ceil rounding. `price = ceil(cost × (10000 + markup_bps) / 10000)`.
- Provider-reported cost wins over the price list.
- `record_usage` never raises and never blocks the request.
- One row per billed provider response: no double recording from retry wrappers.
- No wallet, no read API/UI, no Simposio Cloud handling, no smart-specific work, nothing in `servers/nextjs`.
- Python tests run from `servers/fastapi` with `uv run pytest`.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A streamed LLM call that is retried by `stream_generate_events` after a rate limit: one row per provider response that returned usage, none for the 429. (Task 4)
2. Sync `client.generate` inside the template ThreadPoolExecutor: the row carries the owner and `slide`. (Tasks 3, 4, 8)
3. Nested scopes: video export → TTS rows are `voice`, animation rows are `animation`, all with the deck id. (Task 8)
4. Unknown model with no provider cost: row written as `unpriced`, request succeeds, one warning. (Task 2)
5. App shutdown with queued rows: drained before engines are disposed. (Task 3)
6. Avatar job completes but download fails: row exists. (Task 7)

---

### Task 0: Verify what OpenRouter returns (no code committed)

**Files:** a throwaway script in `$PANE_SCRATCH_DIR` (or a scratch dir), using the dev `.env` keys.

- [ ] **Step 1:** One real call per channel with the configured models, logging the raw JSON and headers:
  - chat completion, non-streamed and streamed (`anthropic/claude-haiku-5.5`): is `usage.cost` present? where are cached tokens?
  - image via `images.generate` and via chat with `modalities` (`google/gemini-nano-banana-3`): usage/cost?
  - `/audio/speech` (`google/gemini-3.8-flash-tts`): any cost or generation id in headers?
  - avatar job (`heygen/heygen-avatar-6-turbo`) on a 3-second clip: does the status response carry cost or duration?
- [ ] **Step 2:** Also check how llmai exposes them: print `ResponseUsage.details` for the LLM call.
- [ ] **Step 3:** Write the findings (field names, which channels have cost) into the spec's "Verification" section. Tasks 4–7 read cost from exactly those fields.

### Task 1: Table, model and migration

**Files:**
- Create: `servers/fastapi/enums/usage_kind.py` (`UsageKind` str enum incl. `UNSCOPED`; `UsageChannel`)
- Create: `servers/fastapi/models/sql/ai_usage_event.py` (`AiUsageEventModel`, columns as in the spec)
- Modify: the module that imports all SQL models for `create_db_and_tables` (follow how `async_task` is registered)
- Create: `servers/fastapi/alembic/versions/<rev>_add_ai_usage_event.py` (down_revision = current head; skip if table exists; indexes `owner_id`, `presentation_id`, `created_at`, `(owner_id, created_at)`; FK `owner_id → user.id ON DELETE SET NULL`)
- Test: `servers/fastapi/tests/unit/test_migrations.py` (extend)

- [ ] **Step 1:** Failing test: upgrade to head on a temp SQLite DB creates `ai_usage_event` with the columns and indexes; downgrade drops it.
- [ ] **Step 2:** Implement enum, model, migration. Check `alembic heads` has a single head.
- [ ] **Step 3:** `uv run pytest tests/unit/test_migrations.py -v` → PASS. Commit.

### Task 2: Price list and cost computation

**Files:**
- Create: `servers/fastapi/constants/ai_pricing.py` (`PRICE_LIST_VERSION`, `PRICES: dict[tuple[str, str], dict[str, Decimal]]`)
- Create: `servers/fastapi/services/ai_usage/pricing.py` (`UsageUnits` dataclass, `compute_cost`, `apply_markup`, `markup_bps_from_env`)
- Modify: `servers/fastapi/utils/get_env.py` (`get_ai_usage_markup_percent_env`)
- Test: `servers/fastapi/tests/unit/test_ai_usage_pricing.py`

- [ ] **Step 1:** Failing tests:
  - 1,000 input + 500 output tokens at $1/M and $5/M → 3,500 nano-USD.
  - Reasoning tokens billed as output when the entry has no `reasoning_tokens` price.
  - 10 tokens at $0.10/M → 1 (ceil, never 0).
  - Unknown `(provider, model)` → `(None, None)`.
  - Markup 20% on 3,500 → 4,200; markup bps from `AI_USAGE_MARKUP_PERCENT="12.5"` → 1250; empty/invalid → 0 with a warning.
- [ ] **Step 2:** Implement with `Decimal` only (no float). Fill `PRICES` for the dev models from their official pricing pages (OpenRouter model pages for the four dev models; Vertex AI and HeyGen API pricing pages for the production candidates), with the page URL as a comment on each entry. Do not invent numbers: leave a model out if its page cannot be checked.
- [ ] **Step 3:** `uv run pytest tests/unit/test_ai_usage_pricing.py -v` → PASS. Commit.

### Task 3: Scope, recorder and writer

**Files:**
- Create: `servers/fastapi/services/ai_usage/__init__.py` (exports `usage_scope`, `record_usage`, `UsageUnits`)
- Create: `servers/fastapi/services/ai_usage/scope.py` (contextvar; `usage_scope(kind, presentation_id=None)` context manager; innermost kind wins, presentation inherited)
- Create: `servers/fastapi/services/ai_usage/recorder.py` (`record_usage(...)`; `UsageWriter` with `start(loop)`, `drain()`; batch insert with its own `async_session_maker` session)
- Modify: `servers/fastapi/api/lifespan.py` (start writer after migrations; `await drain()` before `dispose_engines()`)
- Test: `servers/fastapi/tests/unit/test_ai_usage_recorder.py`

- [ ] **Step 1:** Failing tests:
  - Nested scopes: outer `slide`+deck A, inner `voice` → row `voice`, deck A.
  - No scope → `unscoped` + warning logged.
  - Owner comes from `set_current_owner_id`.
  - Recording from `asyncio.to_thread` and from a `ThreadPoolExecutor` with `copy_context().run` keeps owner and scope.
  - Provider cost `0.0123` USD → `cost_source=provider`, 12,300,000 nano; without it → `price_list` + version; neither → `unpriced`.
  - A failing insert logs and does not raise; `record_usage` before the writer started is still written after `start` (queue created lazily, or rows buffered).
  - `drain()` writes everything queued.
- [ ] **Step 2:** Implement. `record_usage` wraps its whole body in `try/except Exception: logger.exception`.
- [ ] **Step 3:** `uv run pytest tests/unit/test_ai_usage_recorder.py -v` → PASS. Commit.

### Task 4: Metered LLM client

**Files:**
- Create: `servers/fastapi/utils/llm_client.py` (`get_llm_client(config)` → `MeteredLLMClient`)
- Modify: the 18 files that call `llmai.get_client(` (`grep -rln "get_client(" --include=*.py . | grep -v .venv`)
- Test: `servers/fastapi/tests/unit/test_llm_client_metering.py`

- [ ] **Step 1:** Failing tests with a fake llmai client:
  - Non-streamed `generate` → one row with tokens from `response.usage`, model from kwargs, provider from config.
  - Streamed `generate` → events pass through unchanged and in order; one row when the completion chunk passes; none if the stream raises before it.
  - `tools=[WebSearchTool()]` → `requests=1`.
  - Provider cost read from the field found in Task 0.
  - Guard: no `llmai.get_client` call outside `utils/llm_client.py` (scan source files).
- [ ] **Step 2:** Implement the wrapper (delegate every other attribute with `__getattr__`), then replace all call sites. Provider name: `get_llm_provider().value`; Codex/OAuth providers record like any other.
- [ ] **Step 3:** `uv run pytest tests/unit -q` → PASS (existing LLM tests must not change behaviour). Commit.

### Task 5: Image generation

**Files:**
- Modify: `servers/fastapi/services/image_generation_service.py` (`generate_image_openai`, `_generate_image_google`, `generate_image_openai_compatible`, `_generate_openai_compatible_image_via_chat`; `usage_scope(IMAGE)` in `generate_image`)
- Test: `servers/fastapi/tests/test_image_generation_openai_compatible.py` and a new `tests/unit/test_image_generation_usage.py`

- [ ] **Step 1:** Failing tests: each paid method records `images=1` with provider/model, tokens and provider cost when the fake response has them; Pexels/Pixabay/ComfyUI record nothing; a failed provider call records nothing; the fallback from `images.generate` to chat records only the call that produced the image (plus the first if it returned billed usage).
- [ ] **Step 2:** Implement. Commit.

### Task 6: TTS

**Files:**
- Modify: `servers/fastapi/services/speaker_note_tts_service.py` (`synthesize_speech`: scope `voice`, one `record_usage` after success)
- Modify: `servers/fastapi/utils/vertex_tts.py` (return `usage_metadata` with the audio)
- Test: `servers/fastapi/tests/unit/test_speaker_note_tts_usage.py`

- [ ] **Step 1:** Failing tests: one row per successful synthesis with `characters` = clipped length and `audio_ms` from the audio; a retry after failure records once; chat-audio and Vertex transports add tokens.
- [ ] **Step 2:** Implement. Commit.

### Task 7: Avatar

**Files:**
- Modify: `servers/fastapi/services/slide_avatar_generation.py` (`run_avatar_generation_task`: scope `avatar` + deck id; record in `_poll`/`_generate` when status is complete, before `_save`)
- Modify: `servers/fastapi/services/heygen_lipsync.py` (expose cost from the status response if Task 0 found one)
- Test: `servers/fastapi/tests/unit/test_heygen_lipsync.py`, new `tests/unit/test_avatar_usage.py`

- [ ] **Step 1:** Failing tests: completed job → one row, `video_ms` = narration audio duration, `external_id` = job id; failed job at provider → no row; completed then download error → row exists.
- [ ] **Step 2:** Implement. Commit.

### Task 8: Scopes at the owners of the work

**Files (scope set inside the function, per the spec table):**
- `api/v1/ppt/endpoints/presentation.py`, `outlines.py`, `slide.py`, `template.py`, `chat.py`, `slide_animations.py`, `slide_avatars.py`
- `services/pptx_import/service.py` (`build_imported_deck` → `import`)
- `utils/llm_calls/generate_speaker_notes.py`, `translate_speaker_notes.py`, `align_speaker_script.py`; `_prepare_guided_video_notes` (→ `notes`)
- `utils/llm_calls/generate_slide_animations.py` (`generate_slide_animations` → `animation`)
- Test: `servers/fastapi/tests/unit/test_ai_usage_scopes.py`

- [ ] **Step 1:** Failing tests with the metered client faked: calling each owner function records the expected kind; `generate_presentation_handler` with images and notes records `slide`, `image`, `notes`, `animation` all with the deck id; a chat tool image records `image`; template generation in the executor records `slide` with the owner.
- [ ] **Step 2:** Implement. Streaming endpoints: set the scope inside the generator body, not around `StreamingResponse(...)` creation.
- [ ] **Step 3:** `uv run pytest tests -q` → PASS. Commit.

### Task 9: External web search

**Files:** Modify `servers/fastapi/utils/web_search.py` (`search_web`); Test: `tests/unit/test_web_search_usage.py`

- [ ] **Step 1:** Failing test: Tavily/Exa/Brave/Serper success → `requests=1` row with provider name; SearXNG → none; HTTP error → none.
- [ ] **Step 2:** Implement. Commit.

### Task 10: Report script

**Files:** Create `servers/fastapi/scripts/ai_usage_report.py`; Test: `tests/unit/test_ai_usage_report.py`

- [ ] **Step 1:** Failing test on a temp DB with seeded rows: `--month 2026-12 --by model` totals units, cost, price (USD, 6 decimals); counts `unscoped` and `unpriced`.
- [ ] **Step 2:** Implement (reads `DATABASE_URL` like the app). Commit.

### Task 11: End-to-end check on the dev stack

- [ ] **Step 1:** `docker compose up production` on the branch. As a test user: generate a 5-slide deck with images, speaker notes, animations, TTS and one avatar; send two chat messages; import a small `.pptx`.
- [ ] **Step 2:** `scripts/ai_usage_report.py --by kind` shows all eight kinds with the test user, zero `unscoped`; rows for the dev models are `provider`-costed where Task 0 found a cost.
- [ ] **Step 3:** Compare the total with the OpenRouter activity page for the same minutes. Write the difference and any gaps in the spec's status line. Stop and report if above 2%.
