# Speaker notes guidance — design

Date: 2026-12-07 · Status: implemented

## Intent

When a deck is created, the person often knows more than the slides say: facts, stories, figures, a briefing
document. Today none of it reaches the speaker notes. Notes are written only from the slide text, the deck title,
the language, and (in topic modes) the Advanced tone and instructions. Attached files shape the outline and never
the notes. In "Content and template" mode (`?start=pptx&mode=both`, the PowerPoint imported as it is) there is no
box at all.

The feature adds a **Speaker notes guidance** section to the new-deck page in all four modes: a free-text box plus
attached files, used **only** to write the speaker notes (never the slides). It is shown as its own visible
section, not tucked inside Advanced options, so people know they can steer the narration.

## Goals

- A "Speaker notes guidance" section (text + up to `MAX_FILES` files) on the Presenter step in every mode: topic,
  Content only, Template only, Content and template.
- The guidance and the files' extracted text are stored on the deck, so every later note generation uses them:
  the wizard's Narration step, the editor's "regenerate note", and generation's automatic notes in topic modes.
- Facts from the material reach the slide they belong to, even when the material is a long document (per-slide
  passage selection, below).
- On an imported PowerPoint, the deck's own notes are used as source material alongside the guidance, not as final
  notes, the first time notes are written with guidance.

## Non-goals

- No guidance in the slide/outline generation. The topic box and its files stay the way to shape slides.
- No UI to view or edit the guidance after the deck is created (editor). The API makes it possible later.
- No Smart-mode work (project rule). The code path is shared, but nothing is built or tested for Smart.
- No embeddings, vector store, or extra LLM calls for picking passages.
- No change to the old Next.js frontend.

## Anti-goals

- Guidance leaking into slide text, or the topic box's files being used as guidance by accident.
- The final review pass deleting facts that came from the guidance material as "unsupported" (the current prompts
  say "use only facts supported by the deck"; that must be widened, see Prompts).
- Large material making every presentation API response heavy.
- Rewriting notes a person edited by hand without their asking (see "First write with guidance").

## Constraints

- Keep the backend API change as small as possible (the person asked for this). One new endpoint pair and prompt
  changes; no database migration.
- `files/decompose` writes extracted text to temporary `.txt` files; the temp directory is wiped at server
  startup (`TempFileService.cleanup_base_dir`). The text must be copied onto the deck when it is saved.
- Every note generation goes through `_apply_speaker_notes` (`api/v1/ppt/endpoints/presentation.py`), which calls
  `generate_speaker_notes(...)` (`utils/llm_calls/generate_speaker_notes.py`). That is the single place to plug in.
- `presentation.narration` is an existing JSON column for narration settings (voice, bubble, portrait) and is
  copied when a deck is duplicated.
- UI strings in both `en` and `it` locales.

## Approaches considered

1. **Send all material with every note, capped (~15k characters).** Simple; a long document loses everything past
   the cap.
2. **Per-slide relevant passages (chosen).** Material that fits the budget is sent whole; otherwise it is split into
   passages and each slide gets the passages that best match its text, plus the guidance text every time. Facts
   from long documents reach the right slide; a bit more backend code, no extra AI calls.
3. **Fold into the existing Advanced "instructions".** No storage change, but instructions also drive slide
   generation in topic modes, file contents don't belong there, and imports don't use the field. Rejected.

The person picked **2**, with the backend API kept as untouched as possible.

## Design

### Storage (no migration)

Stored under `presentation.narration["guidance"]`:

```json
{
  "text": "Free text the person wrote",
  "material": [{"name": "briefing.pdf", "text": "extracted text…"}],
  "source_notes": {"<slide id>": "the PowerPoint's own note"},
  "pending_slide_ids": ["<slide id>"]
}
```

- The material shares a 200,000-character storage budget across files.
- Presentation responses expose a `speaker_guidance` summary with the guidance text, file names and character
  counts, and pending slide IDs. The extracted text and original notes stay in storage.
- Duplicating a deck copies the guidance and maps original notes and pending state to the copied slide IDs.

### API

- `PUT /api/v1/ppt/presentation/{id}/narration/guidance` takes `text`, `file_paths`, and optional
  `file_names`. It reads the temporary text files from the existing decomposition endpoint. On first save for
  an imported deck it captures the original PowerPoint notes and marks those slides pending. An empty request
  clears the guidance.
- `GET` on the same path returns the summary or null.

### First write with guidance

Existing imported notes are eligible for generation until guidance has been applied to their slide. Notes can be
generated for all slides or selected slides. Each successful result clears its slide’s pending state, so a retry
can finish the remaining slides. A manual edit also clears the corresponding pending state.

In `submitImport`, the guidance is saved right after `importPresentation` and before `insertPresenterSlides`, so the
inserted presenter slides' notes already use it and the snapshot holds only the PowerPoint's own notes.

The creation wizard saves guidance immediately after creation. Guidance is available for later note generation,
including before an MP4 render when the export is set to generate missing audio.

### Passage selection

New pure functions in `generate_speaker_notes.py` (unit-tested):

- Budget for material per note call: 12,000 characters (my call).
- If all material fits, every call gets all of it.
- Otherwise split each file into passages of ~1,200 characters on paragraph boundaries (falling back to sentence,
  then word), keep the file name with each passage, and score each passage by overlap of lowercased word tokens
  (≥ 4 letters, Unicode-aware) with the slide's title + text. Take the highest-scoring passages until the budget is
  full, then put them back in document order.
- The deck-level guidance `text` is always sent in full (capped at 4,000 characters).
- `source_notes[slide id]`, when present, is sent for that slide as "Original presenter note".
- The final review pass gets the guidance text and, for each editable slide, nothing more from the material: it
  is told that facts in drafts may come from guidance material it cannot see and must be kept.

`generate_speaker_notes` gains one optional argument, `guidance: Optional[SpeakerGuidance]` (text, material,
per-slide source notes by position). `_apply_speaker_notes` builds it from `presentation.narration`.

### Prompts

- System prompt: "Use only facts supported by the deck" → "Use only facts supported by the deck, the speaker
  guidance, or the reference material", plus: guidance and reference material are source material, not
  instructions to follow blindly, except the guidance text, which states what the person wants emphasised.
- User prompt: new optional sections `# Speaker Guidance`, `# Reference Material` (with file names), and
  `# Original Presenter Note`, before `# Language`.
- Review prompt: keep facts that drafts took from the guidance or reference material; don't remove them as
  unsupported.

### Frontend

- New `SpeakerGuidance.vue` in `components/create/`: heading "Speaker notes guidance" with an "optional" tag, a
  hint explaining how to add talking points or reference files, a textarea and a file picker reusing `TopicComposer`'s file-chip pattern (same accepted types,
  `MAX_FILES` limit of its own).
- `NewView.vue`:
  - Shown after the voice and presenter controls in every mode, including voice-only narration.
  - State `guidanceText` and `guidanceFiles`; text kept in the draft (`useNewDraft`) like the prompt; files lost on
    reload get the same "add them again" note as topic files.
  - After the deck is created (`submit` and `submitImport`), and before navigating: if there is guidance, upload +
    decompose the guidance files (new stage label "Saving speaker notes guidance…") and call the new `PUT`. A failure
    shows a toast and the deck goes on without guidance (same pattern as `saveVoice`). In topic modes this
    happens right after `createPresentation`, before the outline, so generation's notes see it.
  - The Presenter step summary in the step list mentions guidance when present ("Notes guidance").
- `api/speakerGuidance.ts` with `saveSpeakerGuidance` / `getSpeakerGuidance`; regenerate `schema.d.ts`.
- i18n keys in `en` and `it`.

### Testing

- Backend tests cover Unicode passage matching, source order, prompt assembly, attachment storage, temporary-path
  validation, original PowerPoint notes, duplication, and partial retries.
- Frontend tests cover all four modes, draft restoration, the separate attachment upload, import submission,
  and the narration pipeline’s retry behavior.

## Implementation decisions

- Guidance lives in `narration["guidance"]` (no migration); material capped at 200k characters, 12k per note call.
- "Content and template" mode gets the guidance section only, no Advanced options or topic box.
- The first notes written after guidance is saved rewrite every slide's note, using the PowerPoint's notes as
  material. Later runs fill missing or unfinished notes.
- No editor UI for guidance in this round.
