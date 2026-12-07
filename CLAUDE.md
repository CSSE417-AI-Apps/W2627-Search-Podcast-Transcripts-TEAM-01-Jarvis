# Podcast Transcript Search (CSSE 417, Team 01 "Jarvis")

A public web app that searches the transcripts of podcast episodes and jumps the audio player to **the moment** a topic comes up. A Gemini "librarian" points listeners to where to listen, not what the answer is. **It is not an agent:** each answer is one model call, and our code decides what to retrieve.

## Phases

| Phase | What | Folder |
|---|---|---|
| **0 (current)** | RSS → transcripts → chunks → ChromaDB → command-line search | `phase_0_command_line_search/` |
| 1 | Local Flask JSON API + static pages (`public/`), Gemini summary and chat | `phase_1_local_flask_app/` |
| 2 | Same app on Firebase Hosting + Cloud Function, Firestore vector search, Gemini and embeddings on Vertex AI | `app/` |
| 3 | Keep it current: a scheduled cloud pipeline adds new episodes, and new podcasts can be added | `app/` |

ChromaDB is the vector database for Phases 0–1. Firestore vector search comes in Phase 2, not before.

Each phase folder stands alone: no shared module across phases, so some duplication is fine. Phase-specific notes go in a `CLAUDE.md` inside that phase's folder; read it before working on that phase.

**Podcasts:** start with Story@Rose (`story-at-rose`), then add more. The target is 2+ podcasts and 200+ episodes with timestamped text. Check each feed for `<podcast:transcript type="text/vtt">` before transcribing anything.

## Names (slugs)

Every podcast and episode is named by a slug made from its title, and slugs are the folder and file names.

- Lowercase ASCII letters and numbers only (accents become plain letters), with hyphens between words. Apostrophes, straight or curly (`’`), are dropped. For example, `#142: AI & You — Part 2!` → `142-ai-you-part-2`.
- At most 60 characters, cut at exactly 60 even mid-word (with no trailing hyphen).
- **Podcast slugs** live in `podcasts.json` and can be edited by hand before anything runs.
- **Episode slugs are given once and never recomputed.** `episodes.json` stores each episode's RSS `guid` next to its slug. Later runs match by `guid` and reuse the saved slug, even if the title changes. If two episodes get the same slug, number them by date: the oldest keeps the plain slug, then `-2`, `-3` and so on.

## Data layout (Phases 0–1)

```
data/
  podcasts.json                          hand-written: slug, title, feed URL, enabled     [committed]
  {podcast}/show.json                    show info and cover art                          [committed]
  {podcast}/episodes.json                s1: every episode, oldest first                  [committed]
  {podcast}/raw_transcripts/{slug}.vtt   s2: the feed's VTT, as published                 [gitignored]
  {podcast}/audio/{slug}.mp3|.m4a        s2: only when there's no VTT                     [gitignored]
  {podcast}/transcripts/{slug}.json      s3: {slug, source, segments[]}                   [committed]
  {podcast}/chunks/{size}/{slug}.json    s4: sizes 500 and 1000                           [gitignored]
  chromadb/                              s5: one collection per size, `chunks_{size}`     [gitignored]
  logs/                                  long runs                                        [gitignored]
```

Episode fields in `episodes.json`: `guid, slug, title, date` (ISO 8601), `description` (plain text), `audio_url, audio_type, duration_seconds, vtt_url` (null if none).

Rule of thumb: commit what's slow to make (transcripts: Whisper takes hours), ignore what's big (audio, ChromaDB) or quick to rebuild (VTTs, chunks). Never commit audio, chunks or ChromaDB.

## Pipeline conventions

- One script per stage (`s1_discover.py` … `s6_search.py`). **Run every script from the repo root** by path, e.g. `python phase_0_command_line_search/s4_chunk.py`, so the VS Code Run button works and `data/...` paths are relative to the repo root.
- A stage reads the previous stage's folder and writes its own. It **skips finished work**, so a crash costs nothing. Support `--limit N`, `--force` and `--podcast`.
- Downloads stream to `{file}.part` and are renamed only when complete.
- Chunk IDs are `{podcast}/{slug}/{NNN}` and must be identical on rebuild.
- Keep timestamps through every stage. Chunks group **whole segments** (never split one), so `start`/`end` are exact.
- Chunk sizes are in **characters**, not tokens: 500 (100 overlap) and 1000 (150 overlap).
- Every transcript starts with header segments (`Podcast episode title: …`, `Podcast episode description: …`, speaker `Episode info`, `start = end = 0`). Downstream stages treat them as ordinary transcript.
- Chroma metadata values are strings, numbers or booleans only. Copy episode fields (title, date, `audio_url`) onto every chunk.
- Show users **similarity** (`1 − distance`, cosine), never raw distance.
- Use the plain `chromadb` client and plain Python. No LangChain.
- One `requirements.txt` at the repo root.

## App conventions (Phase 1+)

- `public/` is static HTML/CSS/JS with no server templates; Flask serves only `/api/*` JSON. This keeps Phase 2 a move, not a rewrite.
- Prompts live in `prompts/system.txt` and `prompts/user.txt` (Firestore `prompts/*` in Phase 2), never in code. Re-read per request; the summary cache key includes a hash of the prompt text.
- Model output is untrusted: render it by building DOM nodes, never `innerHTML`.
- Server-side caps on chat (question length, history, follow-ups, output tokens). Never accept conversation context from the browser.
- Flask binds to `127.0.0.1`. Gemini model names change often; check `client.models.list()` instead of assuming one exists.

## Environment and secrets

- Teammates use different machines (macOS and Windows). Don't assume one OS. Personal setup notes go in your own `CLAUDE.local.md`, which is gitignored.
- Secrets go in a gitignored `.env` (Phase 1), `functions/.secret.local` (emulator) or Secret Manager (cloud). This repo is public.

## Long-running and paid operations

- Don't start long jobs yourself (Whisper over many episodes, full re-index). Test with `--limit 3`, then give us the command to run.
- **Never run anything that spends money or creates cloud resources without asking first:** `firebase deploy`, `gcloud … create`, enabling APIs, changing billing, any script flag that writes to the cloud.
- Never propose services that bill by the hour whether used or not: Vertex AI Vector Search endpoints, VMs, Cloud SQL/AlloyDB, functions with `min_instances > 0`. Use only scale-to-zero, pay-per-use services.
- In Phase 2 the budget kill switch is built and tested (dry run) before anything that can spend money. Firestore rules deny all client access; never "test mode".

## Working with us

We're instructors building the reference solution. Skip the tutoring; be a capable colleague.

- **Ask before design decisions:** architecture, data model, prompts, chunking, retrieval, evaluation. Offer options with tradeoffs and a recommendation. Mechanics (boilerplate, config, renames) you can just do.
- **Be honest.** Don't invent APIs or flags; check the installed version or the docs. Don't say something works unless you ran it.
- **Stay in scope.** Change only what the task needs; don't rewrite teammates' code unasked. Flag anything that affects them.
- After a change, say in a few lines what changed and how to test it.

## Code style

- Every Python script has a `main()` function and ends with `if __name__ == "__main__": main()`. Helper functions get short docstrings. Use this layout unless there's a good reason not to.

## Git rules (CSSE 417)

- `main` is protected. Every change goes on a **branch** and reaches `main` through a **pull request** that teammates approve (two approvals on a team of 3). If someone is about to work on `main`, remind them to make a branch first.
- Never try to get around these rules: no force-pushing, no pushing to `main`, and never suggest turning off or editing the ruleset.
- Never run `git commit` or `git push`, and never create, approve or merge pull requests. The humans on this team do those in GitHub Desktop and on github.com.
- Read-only git commands (`status`, `diff`, `log`, `fetch`) are fine.
- You may resolve merge conflicts by editing the conflicted files. If you start a merge yourself, use `git merge --no-commit` so a human makes the merge commit.
- When asked to review a pull request, write the review comments in chat for a human to edit and post. Do not post them.
