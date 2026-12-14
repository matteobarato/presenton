# Simposio — project notes for Claude

## Frontend

- `frontend/` is the new Vue 3 + Vite + shadcn-vue + Tailwind v4 app that replaces `servers/nextjs` in phases. The phase 1 spec is `docs/superpowers/specs/2026-11-06-vue-frontend-phase1-design.md`. Do not modify `servers/nextjs` (the old frontend) as part of new-frontend work, except the shared slide renderer below.
- The Template V2 renderer lives in `servers/nextjs/shared/slide-renderer` and is the single source for the Vue editor/preview (`@/render/legacy/*` alias) and the export/MP4 capture (Next.js `/api/video-composition`). Change rendering there so editor, preview and video stay identical; vendored fonts in `vendor/fonts` must exist in both `frontend/public` and `servers/nextjs/public`.
- **Template-based generation only.** The new frontend supports template-based presentation generation (outline → template → slides). Smart presentations (`generation_mode: "smart"`, `/api/v2/ppt/presentation/generate/smart*`, `slide/edit-html`) are out of scope: do not build UI or features for them. All future work is based on templates only.
- Importing a `.pptx` as a deck ("From PowerPoint", `presentations.source = "pptx"`) is allowed: imported slides use the template-v2 element model and get no Smart features; nothing may rebuild them from a template.
- Existing smart slides in old decks may still render through `SlideView` (already built), but they get no smart-specific features or fixes.
- Project skills: `simposio-templates` (template/layout design), `simposio-pdf-template` (PDF → bundled template with a render/compare/review loop until the style matches) and `simposio-decks` (research → generate → verify → fix decks through the API, and edit existing decks on a copy). UI screenshots of the Vue app need `SIMPOSIO_APP_URL` (dev `http://localhost:5173`; `:5001` serves the old Next.js UI).
- Dev: run the backend stack (`docker compose up production`), then `docker compose -f docker-compose.frontend.yml up` (Vite on :5173, proxied to the stack on :5001).
- Production: `docker compose -f docker-compose.prod.yml up -d --build` (files in `docker/prod/`). nginx proxy, Vue app, API, and the old Next.js as a hidden `renderer` still doing export, video composition, template routes and five `/api/*` routes the Vue app calls. A change to routing in `nginx.conf` also needs `docker/prod/proxy.*.conf`.
