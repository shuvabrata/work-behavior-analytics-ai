# Plan 082: Capture the README demo media (screenshots and demo videos)

> **Executor instructions**: This plan is mostly a *manual recording protocol*.
> The media cannot be produced by a coding agent — the agent's job is to perform
> the doc edits and the release upload, and to hand the operator the casting
> sheet. Follow the steps in order. If anything in "STOP conditions" occurs, stop
> and report — do not improvise.

> **Drift check (run first)**: `git diff --stat edfa0e57..HEAD -- README.md GALLERY.md images/`
> If either document or the image set changed since this plan was written,
> re-read them before editing. The WBA ids in the casting sheet are tied to the
> simulation corpus currently loaded on the `wba-sim` stack; if the corpus was
> regenerated, re-run the selection queries in Appendix A first.

## Status

- **Priority**: P2
- **Effort**: L (recording is the bulk; edits and upload are small)
- **Risk**: LOW for edits, MEDIUM for recording (manual, hardware-dependent)
- **Depends on**: PR #424 / branch `feature/readme_redo` (the reworked docs)
- **Category**: documentation / demo media
- **Planned at**: commit `edfa0e57`, 2026-12-07
- **Last updated**: 2026-12-24 — Steps 1–6 complete. All 9 clips play inline from
  GitHub `user-attachments`; the `docs-media` release was deleted as unreferenced.

### Progress tracker — read this first

| Step | What it is | Owner | Status |
|---|---|---|---|
| 1 | Rewrite `<video>` embeds as poster links (text only) | agent | **DONE** — `6aa27354` |
| 2 | Re-shoot the screenshots on the sim stack | operator | **DONE** — `f31fcf1b`, refreshed in `214f62a5` |
| 3 | Record the sim-stack clips | operator | **DONE** — 8 MP4s in `~/wba-demo-clips/` (includes 3h `query-editor`, added after the fact) |
| 4 | the `connectors.png` screenshot + the `connectors` clip on the real stack | operator | **DONE** — `connectors.png` re-shot (`214f62a5`); `connectors.mp4` recorded (1.5 MB) |
| 5 | `gh release create docs-media` + upload the 9 MP4s | agent | **SUPERSEDED** — the release was created and used, then deleted once the clips moved to `user-attachments` (see deviations) |
| 6 | Commit the docs and images | agent | **DONE** — `7bcbbb7d` (docs, plan, and index committed) |

**All steps complete.** The nine clips play inline from GitHub `user-attachments`,
every doc link resolves, and the docs are committed.

### Deviations from the plan as written

- `connectors.png` was re-shot **during Step 2's runs** on a real-connector stack
  (it shows GitHub/Jira/Confluence *Configured* and both MCP servers connected),
  not deferred to Step 4 as the Step 2 text below says.
- `collaboration-explain.png` was added — the "Why this collaboration weight?"
  explain modal. It is a screenshot only; it has no clip.
- `settings.png` is the **Graph Styling** page (`/app/settings/graph-styling`),
  not `/app/settings/runtime`.
- `query-editor.mp4` (Step 3h) was **added after Step 3 was completed.** The docs
  referenced the query editor only as a screenshot (`query-editor.png`), never as
  a clip, so the original 8-clip inventory did not include it. The clip is now in
  `GALLERY.md`; the README keeps its two hero clips.
- **All eleven images were renamed from `image-N.png` to their page slug**
  (`graph-explorer.png`, `ego-network.png`, …) so an image and its clip share one
  name. The two screenshot-only images are `collaboration-explain.png` and
  `query-catalog.png`. References in `README.md`, `GALLERY.md` and this plan use
  the new names; earlier commits and their messages use the old ones.
- **The clips moved from release assets to GitHub `user-attachments`.** The
  plan's original hosting decision (release assets linked from poster-image
  thumbnails) made every clip *download* rather than play: GitHub serves release
  assets with `content-disposition: attachment`. GitHub renders an inline
  `<video>` only for `https://github.com/user-attachments/assets/<uuid>`, so the
  nine clips were re-uploaded there and the docs now embed bare player URLs. The
  `docs-media` release was deleted once nothing referenced it.
- **Every clip was re-encoded** with its poster image prepended as a 1-second
  opening frame, because a player's static state is its first frame and every
  clip opened on the same page. `graph-explorer.mp4` and
  `collaboration-network.mp4` also dropped to 24 fps (and CRF 25/27) to fit the
  **per-file** 10 MB free-plan attachment limit; the other seven stayed at 30 fps
  and CRF 22. All nine are now under 10,000,000 bytes.
- **`collaboration-explain.png` and `query-catalog.png` stayed static images.** The
  player model shows the clip's own first frame, not the entry's poster, so
  linking them to a clip would have produced a duplicate player and a mislabeled
  one. They remain screenshots in both files.
- The product was renamed "Work Behavior Analytics AI" → "**Work Behavior
  Analytics**" (`89a8878d`). The **repository** was not renamed, so the
  `shuvabrata/work-behavior-analytics-ai` URLs in the docs remain correct.

## Why this matters

Branch `feature/readme_redo` rewrote the README into a hub with satellite
documents (`FAQ.md`, `GALLERY.md`, `CONTRIBUTING.md`, `queries_catalog/README.md`),
but it references media that **does not exist**:

- `README.md` embeds two videos (`videos/graph-explorer.mp4`,
  `videos/ego-network.mp4`) with `<video src=... controls>` tags.
- `GALLERY.md` embeds seven (`graph-explorer`, `ego-network`, `timeline`, `chat`,
  `search`, `connectors`, `settings`).
- There is **no `videos/` directory** in the repository or its history.

Two problems compound:

1. **GitHub strips `<video>` tags.** GitHub's Markdown sanitizer removes them, so
   even once the files exist they will not play inline on github.com. The current
   embed syntax cannot render, whatever we host.
2. **The committed screenshots showed real data** (the then-named
   `images/image-*.png` depicted a real person id such as
   `github::Person::jworrell`) while any new demo clip recorded on the simulation
   stack shows ACME data. Mixed provenance in one document is visible to a
   reader.

This plan resolves both: it re-shoots all screenshots on the simulated
organization, records the eight demo clips against the same corpus, hosts the
clips as release assets, and converts every `<video>` embed into a poster-image
link that renders on GitHub.

## Decisions already made (do not relitigate)

| Decision | Choice |
|---|---|
| Video hosting | GitHub Release assets on tag `docs-media`, linked from poster images |
| Clip inventory | **9** clips — the 7 named in `GALLERY.md`, plus `collaboration-network`, plus `query-editor` (added after Step 3) |
| Clip length / audio | 20–40 seconds each, **silent** (no narration, no mic) |
| Theme | `executive-dark` (the app default and what existing shots show) |
| Screenshots | All re-shot on the sim stack, **overwriting existing filenames** |
| Poster images | The re-shot screenshot for each clip — no dedicated poster captures |
| Corpus | The corpus **currently loaded** on `wba-sim` (not pinned/reproducible) |
| Capture tool | **OBS Studio** (v33.0.3), Display Capture with **Capture Cursor**, MP4/x264 1920×1080 30fps, silent |
| Connectors clip | Recorded on a **real-connector default stack with a full backfill**, last |
| Upload | `gh release` CLI, `--clobber` for re-records |
| Doc scope | Media, plus the `<video>`→poster-link edits the hosting choice forces |

## Current state

### The embedding that must change

`README.md` (around lines 11 and 50) and `GALLERY.md` (seven occurrences) use:

```html
<video src="videos/graph-explorer.mp4" controls></video>
```

This is a raw HTML block. GitHub renders Markdown files through a sanitizer that
allow-lists a small tag set; `<video>` is not in it, so the tag is dropped and the
reader sees nothing.

### The simulation environment

`docs/design/simulation-environment.md` is the contract for the corpus. Its §11
("What to look for") maps each analytic to the scenario feature that makes it
non-trivial, and is the basis for the casting sheet in Appendix A. Key facts that
shape this plan:

- The default scenario is **ACME**: ~510 people, 6 divisions, ~45 teams, ~120
  repositories, 6-month window.
- Person nodes carry **no `seniority`** property — the simulator derives traits
  but does not emit them (`src/connectors/producers/simulator/generate/github.py`
  builds `PersonAttributes` from name/login/email/url only). Casting must
  therefore be by **measured behaviour** (degree, counts), not by persona label.
- Person ids are **canonical and merged** across providers — verified live: no
  duplicate ids exist. A Person node's id uses one provider prefix (often `jira::`
  or `confluence::`) while carrying `MAPS_TO` links to all three providers'
  `IdentityMapping` nodes.
- The **Connectors page is deliberately empty** on the sim stack: the simulator
  never registers connector configurations. This is why the connectors clip needs
  a different stack (see Step 4).
- Collaboration edges are **computed, not stored** — there is no `COLLABORATES`
  relationship. The org and ego views both run
  `src/api/analytics/collaboration/queries/collaboration_score.cypher` (15 layers)
  on demand.

### Live corpus counts (verified 2026-12-07)

```
Commit 159,388   Branch 43,806   Issue 31,878   PullRequest 27,720
File 27,241      Page 10,395     IdentityMapping 1,609
Sprint 585       Person 549      Epic 342       Blogpost 208
Repository 111   Team 90         Project 57     Space 33       Initiative 10
```

### Theme

`ACTIVE_THEME = "executive-dark"` in `src/domain/theme_tokens.py:29`. The existing
screenshots are dark. Record in dark; do not toggle the theme.

### The pages and their deep links

| Clip | Route | Deep-link parameter |
|---|---|---|
| Graph explorer | `/app/graph` | (catalog selection is in-page) |
| Ego network | `/app/collaboration/person` | `?person=<wba_id>` |
| Org collaboration network | `/app/collaboration` | (in-page controls) |
| Activity timeline | `/app/timeline` | `?wba_ids=<key>[,<key>…]` |
| AI chat | `/app/chat` | (typed in-page) |
| Search | `/app/search` | (typed in-page) |
| Connectors | `/app/connectors` | `/app/connectors/<type>` for the detail page |
| Settings | `/app/settings` | `/app/settings/graph-styling` |

The deep-link contracts are defined in `src/domain/person_network_url.py`
(`person`, `max_collaborators`) and `docs/design/activity-timeline-design.md` §6
(`wba_ids`, `scope`, `group`, `from`, `to`). Both are **inbound-only** in v1 — do
not expect the page to write the URL back.

## STOP conditions

- The `wba-sim` stack is not running or the corpus counts differ substantially
  from the table above (someone regenerated the corpus) → re-run Appendix A and
  re-derive the casting sheet before recording.
- Any casting subject in Appendix A no longer resolves by its WBA id.
- `gh` is not authenticated with push rights to the repository.
- The connectors clip cannot be recorded because real GitHub/Jira/Confluence
  credentials are unavailable → stop; do **not** substitute placeholder
  credentials into the real stack.
- The two stacks would run simultaneously → stop; they publish the same host
  ports and must never overlap (see the header of `docker-compose.sim.yml`).

## Step 1 — Rewrite the video embeds as poster links (agent) — ✅ DONE (`6aa27354`)

This is the one part an agent can do without the media existing. It must land in
the same change as the media, but can be prepared first.

**1a.** Choose the poster for each clip — the re-shot screenshot of the same page:

| Clip slug | Poster image |
|---|---|
| `graph-explorer` | `images/graph-explorer.png` (graph traversal) |
| `ego-network` | `images/ego-network.png` (per-person ego network) |
| `collaboration-network` | `images/collaboration-network.png` (org collaboration network) |
| `timeline` | `images/timeline.png` (new — see Step 2) |
| `chat` | `images/chat.png` |
| `search` | `images/search.png` |
| `connectors` | `images/connectors.png` |
| `settings` | `images/settings.png` (new — see Step 2) |

Note: the timeline and settings pages have **no existing screenshot**. The branch's
`images/` set covers graph, ego, org, catalog, editor, chat, connectors, search —
not timeline or settings. Re-shoot those two beyond the existing eight, as
`timeline.png` and `settings.png`.

**1b.** Replace every `<video src="videos/<slug>.mp4" controls></video>` with a
poster link:

```markdown
[![<caption>](images/<poster>.png)](https://github.com/<owner>/<repo>/releases/download/docs-media/<slug>.mp4)
```

**1c.** Add the missing `collaboration-network` entry to `GALLERY.md`'s "Demo
clips" section, and keep the README's two hero embeds (now as poster links).

**Verification:** `grep -c "<video" README.md GALLERY.md` → 0 for both.

## Step 2 — Re-shoot the screenshots on the sim stack (operator) — ✅ DONE (`f31fcf1b`, refreshed `214f62a5`)

Record all stills against the **currently loaded** `wba-sim` corpus, dark theme,
browser at 100% zoom, window ~1900px wide (matching existing image dimensions).

**2a.** Bring up the stack (if not already):
`docker compose -f docker-compose.yml -f docker-compose.sim.yml up -d`

**2b.** Log in at `https://localhost/app` as `app-admin`. **First login forces a
password change** (`deploy/keycloak/realm-wba.json.template` seeds the account as
temporary with a required update-password action). Complete that change before
recording anything — do not let it appear in a clip.

**2c.** Capture, overwriting the existing files in place:

| File | Page | Subject |
|---|---|---|
| `images/connectors.png` | `/app/connectors` | index cards (**defer to Step 4** — needs the real stack) |
| `images/chat.png` | `/app/chat` | a completed exchange |
| `images/graph-explorer.png` | `/app/graph` | a graph-view catalog result |
| `images/collaboration-network.png` | `/app/collaboration` | org network, communities visible |
| `images/collaboration-explain.png` (new) | `/app/collaboration` | an edge selected with the **"Why this collaboration weight?"** explain modal open — shows the per-layer score breakdown |
| `images/ego-network.png` | `/app/collaboration/person?person=confluence::Person::8333ccf7fdeb9edc94012acc` | Ben Zhang ego |
| `images/query-catalog.png` | `/app/catalog` | catalog listing |
| `images/query-editor.png` | `/app/catalog/<query>` | query editor |
| `images/search.png` | `/app/search` | results for `release` |
| `images/timeline.png` (new) | `/app/timeline?wba_ids=jira::Person::67b8176b4f61355f207c0758` | timeline lanes |
| `images/settings.png` (new) | `/app/settings/graph-styling` | graph-styling node-type grid with colour swatches (Settings → Graph Styling) |

`images/collaboration-explain.png` documents the **explain affordance** (`src/ui/components/collaboration_explain.py`,
`GET /api/v1/graph/collaboration-network/explain`) — the feature that makes a
collaboration weight auditable. It is a screenshot only, with no corresponding
clip, and it sits directly under `images/collaboration-network.png` in both README and GALLERY.

**Verification:** `ls -la images/` shows eleven files, all with a capture date of today.

## Step 3 — Record the sim-stack clips (operator) — ✅ DONE (8 clips, incl. 3h `query-editor`)

For each clip: open the deep link, let the page settle, start recording, perform
the beats, stop. 20–40s each, **silent** (no mic, no desktop audio).

**Recorder: OBS Studio** (installed, v33.0.3). Display Capture with **Capture
Cursor** ticked; MP4, x264, 1920×1080, 30 fps.

### Filenames — save each clip under exactly this name

The doc links are `.../releases/download/docs-media/<slug>.mp4`, so the names are
fixed. Save all nine into one folder outside the repo (e.g. `~/wba-demo-clips/`).

| # | Save as | Clip |
|---|---|---|
| 1 | `graph-explorer.mp4` | 3a — graph explorer |
| 2 | `ego-network.mp4` | 3b — per-person ego network |
| 3 | `collaboration-network.mp4` | 3c — org collaboration network |
| 4 | `timeline.mp4` | 3d — activity timeline |
| 5 | `chat.mp4` | 3e — AI chat |
| 6 | `search.mp4` | 3f — search |
| 7 | `settings.mp4` | 3g — settings |
| 8 | `connectors.mp4` | Step 4 — recorded on the real stack, **not** here |
| 9 | `query-editor.mp4` | 3h — the query editor (added after Step 3; see below) |

**Lowercase, hyphenated, no spaces.** `Graph Explorer.mp4`, `graph_explorer.mp4`
and `graphexplorer.mp4` all fail to resolve even after upload. Only the nine
names above are correct — the seventh (3g) and ninth (3h) are recorded here; the
eighth (`connectors.mp4`) belongs to Step 4.

### 3a. `graph-explorer` — catalog query to graph, then free exploration

1. Open `/app/graph` (the sidebar's **Graph** item), then the **Catalog** tab in the right panel.
2. In the Catalog tab, pick **GitHub → Cross-Team Reviews** (`queries_catalog/github/cross_team_reviews.yaml`; `default_view: graph`, verified to return data on this corpus — `product-3` alone has 14 contributors across 410 files).
3. Set **Display as → Graph**, then **Run**. The graph renders in the canvas.
4. Drag a node, use FIT, then click a node to show the details panel.

> `/app/catalog` is the *catalog listing* page and has no graph canvas — the graph
> renders only on `/app/graph`, via its right-panel Catalog tab.

### 3b. `ego-network` — scoring options, edge selection, the activity behind a score

1. Open `/app/collaboration/person?person=confluence::Person::8333ccf7fdeb9edc94012acc` — lands directly on **Ben Zhang** (165 review partners, bridges all 45 teams — verified).
2. Show the star render, then open **Filters** and adjust the weight threshold.
3. Toggle **Top 10 / Top 25** collaborator cap.
4. Click an edge → the right panel shows FROM/TO, normalized weight, and the per-layer breakdown (the "activity behind a score").

### 3c. `collaboration-network` — org-wide communities and hubs

1. Open `/app/collaboration`.
2. Let Louvain communities render (colors per community).
3. Use the **Weights/Threshold** and **Top-N** controls in the right panel.
4. Click a node to open the details panel; toggle a community checkbox off/on.

### 3d. `timeline` — chronological history across tools

1. Open `/app/timeline?wba_ids=jira::Person::67b8176b4f61355f207c0758` — **Esme Fernandez** (1,244 commits, 184 PRs, 155 issues — the busiest contributor).
2. Show the lanes, then switch **Group by** day→week→month.
3. Toggle **Scope** activity↔history.
4. Hover an event card → the hover popup.

> **Capture caveat:** the hover popup is a Dash portal rendered *outside* the page
> subtree (`timeline-popup-portal`). A window-scoped capture may miss it; Display
> Capture (the mode this plan specifies) records the whole screen, so it is safe.

### 3e. `chat` — a question answered from the graph

1. Open `/app/chat`.
2. Ask a question the corpus answers well, e.g. *"Who are the top reviewers in the Platform division and which teams do they bridge?"* or *"Which repositories have the most contributors?"*
3. Let the augmented answer stream in full.

> Preflight: the LLM is configured and reachable. Still do one throwaway query
> before recording so the first streamed answer is not a cold start.

### 3f. `search` — people, issues, repositories

1. Open `/app/search`.
2. Search `release` — it returns **three entity types in the top 10** (Person, Epic,
   Issue), so the result cards show three different accent colours. Verified against
   the live corpus; most other terms collapse to a single type (`scheduler`,
   `platform`, `registry` all returned only Issues).
3. Show the result cards across entity types; apply a source filter (GitHub/Jira/Confluence); page through results.

### 3g. `settings` — developer settings, graph styling

1. Open `/app/settings` → show the hub cards (Runtime Settings, Graph Styling, User Management).
2. Open `/app/settings/graph-styling` and show the Dark | Light tabs and the node-type colour grid.
3. **Do not change and save a value** — runtime settings and themes write to the real DB.

### 3h. `query-editor` — the customizable query editor *(added after Step 3)*

1. Open `/app/catalog` (the catalog **listing** page), search a query, and click **Edit**.
   - Or go directly to `/app/catalog/edit/<query-id>` (the slug table in Appendix A names usable ids).
2. Show the metadata block (Name, Owner, Status, Summary, Tags) and the Description.
3. Show the **Queries** section — the **Tabular** and **Graph** view tabs with their Cypher.
4. Show the **Parameters** section, and the **Quick Test** / **View Test** affordances.
5. **Do not click Save** — that writes to the catalog.

Save as `query-editor.mp4`.

**Verification:** eight MP4s recorded from this step's pages in the clips folder,
each named exactly per the slug table above, 20–40s, no audio track.

## Step 4 — Re-shoot `connectors.png` and record `connectors` on the real stack (operator) — ✅ DONE (`connectors.png` in `214f62a5`; `connectors.mp4` recorded)

This is the one clip with a different prerequisite, done **last** so it does not
disturb Step 3's sim corpus.

**4a.** Tear down the sim stack:
`docker compose -f docker-compose.yml -f docker-compose.sim.yml down`

**4b.** Bring up the default stack: `docker compose up -d`

**4c.** Configure real GitHub, Jira, and Confluence connectors in
`/app/connectors` with **real credentials**, and run a backfill so the graph is
populated. Note the cost: `docs/design/simulation-environment.md` §9 puts the
consumer at ~11–12 signals/sec; a full backfill of a real org takes hours. If the
backfill is intractable, record the configuration and **Test Connection** beats
only and note the limitation in the PR — do not fake a scan result.

**4d.** Record `connectors`:
1. Open `/app/connectors` → the library of supported sources.
2. Open `/app/connectors/github` → the configuration detail page.
3. Trigger **Test Connection**, let Recent Actions show the result.
4. Optionally **Run Scan** and let a real result land.
5. Re-shoot `images/connectors.png` here (the index cards with real connectors).

**4e.** Return to the sim stack when done:
`docker compose down` then `docker compose -f docker-compose.yml -f docker-compose.sim.yml up -d`

> Only one stack at a time. A bare `docker compose down -v` here targets the
> default project and would destroy the primary stack's volumes — use the `-f`
> pair for the sim stack.

## Step 5 — Publish the media (agent) — ✅ DONE (release `docs-media`; 9 assets; all URLs 200)

**5a.** Create the release (if it does not exist):

```bash
gh release create docs-media \
  --title "Documentation media — demo clips" \
  --notes "Demo clips embedded by README.md and GALLERY.md. Not a code release." \
  --latest=false
```

**5b.** Upload the nine clips (re-records use `--clobber`):

```bash
gh release upload docs-media \
  ~/wba-demo-clips/graph-explorer.mp4 \
  ~/wba-demo-clips/ego-network.mp4 \
  ~/wba-demo-clips/collaboration-network.mp4 \
  ~/wba-demo-clips/timeline.mp4 \
  ~/wba-demo-clips/chat.mp4 \
  ~/wba-demo-clips/search.mp4 \
  ~/wba-demo-clips/connectors.mp4 \
  ~/wba-demo-clips/settings.mp4 \
  ~/wba-demo-clips/query-editor.mp4 \
  --clobber
```

Filenames must match the slugs exactly — the doc links are
`.../releases/download/docs-media/<slug>.mp4`.

**Verification:** `gh release view docs-media` lists nine `.mp4` assets.

## Step 6 — Commit (agent) — ✅ DONE (`7bcbbb7d`)

`images/` (eleven files, overwritten/in-place), `README.md`, `GALLERY.md`. Commit
message: plain imperative, e.g. `README demo media: re-shot screenshots and demo clips`.

Do **not** commit the MP4s to the repository — they live as release assets only.

**Verification:** `git status` shows no `videos/` directory staged.

## Acceptance criteria

- `grep -c "<video" README.md GALLERY.md` → 0.
- Every poster link in README/GALLERY resolves to an existing file under `images/`.
- `gh release view docs-media` lists all nine MP4 assets.
- `images/` contains eleven screenshots, all re-shot on the sim org (no real-world names).
- No MP4 is committed to the repository.

## Appendix A — Casting sheet (from the live corpus)

All WBA ids verified against the loaded corpus on 2026-12-07. Deep-link prefixes
below are complete paths; prepend `https://localhost`.

### Primary subjects

| Use | Name | WBA id | Why |
|---|---|---|---|
| Ego network (3b) | **Ben Zhang** | `confluence::Person::8333ccf7fdeb9edc94012acc` | 165 review partners, bridges **all 45 teams** — densest ego network |
| Timeline (3d) | **Esme Fernandez** | `jira::Person::67b8176b4f61355f207c0758` | Busiest: 1,244 commits, 184 PRs, 155 issues |
| Org/timeline cross-provider | **Hugo Adeyemi** | `jira::Person::2a9afb975fafffeaa017f4be` | 133 partners, 172 reviews; all three providers merged |
| Chat/search github-name | **Priya Reyes** | `github::Person::priya.reyes` | A `github::`-prefixed canonical id (most ids are jira/confluence-prefixed) |

### Deep links

```
/app/collaboration/person?person=confluence::Person::8333ccf7fdeb9edc94012acc
/app/timeline?wba_ids=jira::Person::67b8176b4f61355f207c0758
/app/timeline?wba_ids=jira::Person::67b8176b4f61355f207c0758,confluence::Person::8333ccf7fdeb9edc94012acc
```

Do not URL-encode the `::` separators — they are valid in a query value
(`docs/design/activity-timeline-design.md` §6.3).

### Busiest repositories

`platform-6` (4,356 commits / 259 files), `product-3` (3,954 / 436 — the most
files), `data-6` (3,572 / 245), `runtime-core` (2,276 / 398). Shared platform
repos (`acme/build-cache`, `acme/api-contracts`, …) show the cross-team structure.

### Teams (for naming in narration/captions)

Largest: Atlas Data (`github::Team::data-6`), Stone Infrastructure
(`github::Team::infrastructure-1`), Delta Product (`github::Team::product-3`),
Northstar Mobile (`github::Team::mobile-5`). Named explicit teams from the
scenario: Runtime Platform, Runtime Developer Experience, Stone Platform.

### Catalog queries verified to return data

`github/cross_team_reviews` (graph), `github/shared_file_commits`,
`github/hotspot_files`, `people_and_identity/*`. Avoid the seven `:BRANCH_OF`
queries (`commits_per_repository`, `pr_velocity_by_repository`,
`long_lived_open_prs`, `cross_domain/epic_to_repository_traceability`, …) — no
producer emits `BRANCH_OF`, so they return empty on both sim and real data
(`docs/design/simulation-environment.md` §1).

## Out of scope

- The MCP interface is documented as *planned* in the README; no clip for it.
- No narrated or long-form clips.
- No reproduction of the corpus; recording is against the live sim data as-is.
- No changes to `docs/design/*` — this plan touches only README/GALLERY/images.
