# Speaker notes from a per-slide script — design

Date: 2026-12-09 · Status: implemented (auto mode, no design review), builds on `2026-12-07-speaker-notes-guidance-design.md`

## Intent

People attach to "Speaker notes guidance" the talk they want the presenter to give, split by slide — often the
transcript of a recorded talk (`SLIDE 0: Title` / `====` blocks, one per slide). The narration (TTS, avatar
video) should then say **their** talk on each slide, cleaned up for speech, not a fresh summary built from facts
scattered across the document. When the deck has slides the script doesn't cover (presenter slides inserted by the
wizard, slides added later), those get a short note in the same voice that fits between the scripted ones.

## What happens today (verified on a 17-slide, 32k-character transcript)

- All attached text is "reference material". Above 12,000 characters it is cut into ~1,200-character passages
  that ignore slide boundaries; each note gets the passages sharing the most rare words with the slide. With the
  sample script every slide received pieces of 7–12 other slides' talk, and some slides lost most of their own
  (slide 8: 2 of 6 sentences; slide 6: 9 of 16).
- The prompt treats material as "sources of facts", asks to "select the main point", and caps notes at the
  verbosity profile (default high: 100–155 words, 2,600 characters). Script sections run 130–490 words.
- The final review pass then edits every note "as one speech" (shortening, removing repetitions), moving the
  narration further from the script.
- Nothing knows which part of the document belongs to which slide, so added slides are no different.

## Goals

- Detect a per-slide script in the guidance files and give each slide its own part, in full.
- Scripted notes keep the presenter's content, order and wording; only fillers, false starts, transcription
  errors (names spelled as on the slides), grammar and speakability are fixed; translated if the deck language
  differs. Length follows the script, not the verbosity profile, up to the TTS input limit (4,000 characters).
- Slides without a script part get a short bridge in the script's voice, aware of the script around them,
  without repeating it.
- Stable mapping: once a script part is tied to a slide (by slide ID), later regenerations, inserted presenter
  slides, deletions and duplicates keep it.

## Non-goals

- Unmarked documents keep today's reference-material behaviour (no LLM segmentation of free text).
- No editor UI to view or change the mapping. No change to slide generation, Smart mode, or `servers/nextjs`.
- No database migration (stored in `presentation.narration["guidance"]`).

## Anti-goals

- A scripted note that drops or invents points, or borrows another slide's talk.
- The review pass rewriting scripted notes.

## Approaches considered

1. **Prompt-only:** tell the model to follow the document more closely. Cheap, but the passage picker still feeds
   it the wrong parts, and the length cap still forces summaries. Doesn't fix the cause.
2. **Script mode with deterministic parsing and ID-based mapping (chosen).** Parse slide markers; map parts to
   slides by position when an imported deck has exactly one slide per part (the common "PowerPoint + its talk"
   case, no extra AI call), otherwise one small alignment call per deck; persist the map by slide ID.
3. **LLM segmentation of any document into per-slide parts.** Covers unmarked scripts but costs a long call per
   deck, is less predictable, and would change behaviour for ordinary reference documents. Possible later.

## Design

### Detecting the script (`utils/speaker_script.py`)

- A marker is a line like `SLIDE 0: Title`, `## Slide 2 – Title`, `[Slide 3]`, `**Diapositiva 4:** Title`
  (`slide`, `diapositiva`, `diapo`, `folie`, `lámina`, `slajd`; a number; optional title). Prose such as
  "Slide 3 shows…" is not a marker. Lines made only of `=`, `-`, `*`, `_`, `~`, `#` are dropped.
- The first guidance file with at least two markers is the script. Text before its first marker stays reference
  material; its sections become the script parts (title + text, in document order; numbering ignored).
- Other files stay reference material with today's passage selection.

### Matching the script to slides (revised after the first real deck)

The first version mapped whole parts to slides and asked each slide sharing a part to say "only its share". The
first real deck (36 PowerPoint slides, a 17-part script recorded on an older version of it, 6 presenter slides
added by the wizard) broke it: the match ran after the presenter slides were inserted and gave the talk to them,
and most parts had to be spread over 2–4 slides. It was redone at sentence level:

- The script is numbered sentence by sentence across parts. Each slide says `[start, end)`: from its first
  sentence to the next talking slide's first. Stored as `narration.guidance.script_ranges = {"<slide id>":
  [start, end] | []}`. Nothing is said twice and nothing is skipped.
- **When:** on `PUT …/narration/guidance` with new material, if the deck already has slides. The import wizard saves
  guidance before inserting presenter slides, so they can never take the talk. Topic decks have no slides yet
  then; they are matched the first time notes are written. Text-only changes keep the ranges. Ranges covering none
  of the current slides (deck rebuilt) are recomputed.
- **How:** an imported deck with exactly one slide per part is matched by position (no AI call). Otherwise one call
  lists the slides (title, 300-character excerpt) and the numbered sentences (with part headings, each cut to 200
  characters) and returns each slide's first sentence or -1 (cover, presenter slide, slide added later; a
  divider takes the sentence introducing its section). Out-of-order or out-of-range starts are dropped; if the
  call fails, parts are spread by position.
- Slides missing from the ranges (added later) or with `[]` are unscripted. A deleted slide's talk is not spoken.
  Duplicating a deck remaps the IDs.

### Frontend

The guidance hint (en/it) tells people that a file split by slide ("SLIDE 1: Title") is used as the script,
slide by slide. No other UI change.

### Testing

Unit tests for marker parsing, sentence numbering, ranges (repair, positional, fallback), the matching call's
listing and fallback, prompt assembly per slide kind, review scope and length limits; endpoint tests for matching
on save before presenter slides exist, positional matching without an AI call, inserted slides staying
unscripted, matching on first generation, persistence, rebuilds, and duplication. Real-model runs on the sample
transcript and on a copy of the first real deck.

## Calls I made (auto mode)

- Length follows the script, ignoring the verbosity choice, capped at the TTS limit (4,000 characters).
- Fillers and misheard names are cleaned; everything else the presenter said is kept, including "as you can see".
- Text before the first marker is treated as reference material, not script.
- One matching call per deck only when the deck isn't an import with one slide per part.

## Verification (real model, sample transcript)

17 scripted slides plus a presenter slide after the cover and a closing slide, Italian, default length:

| | before | after |
|---|---|---|
| share of each slide's own script content kept | 18–49% | 81–94% |
| total words (script: 4,534) | 2,407 | 4,150 |
| fillers / misheard "Jeffos" left | 0 / 0 | 0 / 0 |
| longest note | 1,446 chars | 2,519 chars |

Part titles are not read aloud. The added closing slide can still repeat the script's own last "this concludes"
line in other words; the review is told not to, but it is not guaranteed.

Also fixed on the way: translating a note for narration in another language rejected results over 1,200
characters, below the existing 2,600/4,500 note limits; the limit is now 6,000.

### Real deck (36 imported slides + 6 presenter slides, 17-part script, 188 sentences)

With matching on save and sentence ranges: every sentence said once; dividers took their section's opening
sentence; demo-video slides took their talk; presenter slides got bridges (19–95 words, from their own content);
scripted slides kept 69–100% of their sentences' content words (lower values are renamed terms, not cuts).
Matching took 7–11 seconds.

Also fixed: notes for imported decks read no slide text at all, because the import marks every text box
decorative and the notes reader skipped decorative text (`slide_ui_text(..., include_decorative=True)` now,
like the other readers of imported slides). Every note on an imported slide was written as if the slide had no
text.

Open: the model keeps the deck's spelling "Ge.Fo.S." (dots); a prompt rule to drop the dots did not change it and
was removed. If the voice reads it badly, the guidance text can ask for the spoken form.

## Revision: rewrite for flow, not verbatim (2026-12-09)

The person asked for the script to guide each slide's note rather than be followed word for word: rewritten to
be more fluent, repetition removed, similar content and length.

- **Draft:** the script prompt now says to rewrite the slide's sentences as good spoken narration (reorder,
  merge or split sentences, replace clumsy or repeated wording), keeping every point, example and fact, the
  presenter's voice, and about the same length; no summarizing. It sees the end of the previous slide's script
  ("already said") and the start of the next ("said there, not here").
- **Growth cap:** the model's limit for a script note is 1.4× its script (at least 300 characters), so a short
  script on a busy slide is not filled out with the slide's text or the next slide's talk. A note past it after
  validation retries is still kept, up to the 4,000-character speech limit.
- **Review:** script notes are editable again. The review may rephrase for flow and remove repetition across
  slides, but must keep each note's content from the script (not from the slide) and its length. Scripted decks
  are reviewed 6 slides at a time, in order, each window reading the finished text around it.
- **Guard:** a reviewed script note is kept only if it has at least 80% of its draft's words and at least 50% of
  its content words (two honest rewrites share about 80%; a review that swapped in slide text kept 22%).
  Otherwise that slide keeps its draft.

Real deck (copy of the first one): notes total 87% of the script's words (the near-verbatim version was 91%; the
difference is the transcript's own repetition), no note over 140% of its script, every point checked on the
slides that shrank most.
