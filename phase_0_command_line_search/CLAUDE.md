# Phase 0: Command-line podcast search

Working notes for Phase 0. The root `CLAUDE.md` has the folder and file names, data layout and pipeline conventions; this file adds the stage-by-stage details.

Goal: `python phase_0_command_line_search/s6_search.py "energy and water use of data centers"` returns the right episodes **and the right minute**, with a link that plays from there.

## Stages

Run every stage from the repo root by path (`python phase_0_command_line_search/s1_discover.py`). All of them skip finished work, and take `--limit N`, `--force` and `--podcast FOLDER_NAME` where they make sense.

| Script | Reads | Writes | Notes |
|---|---|---|---|
| `s1_discover.py` | `data/podcasts.json`, RSS feeds | `data/{folder_name}/feed.xml`, `show.json`, `episodes.json` | Cheap. Two steps: `fetch_feeds()` saves each feed (skipped if `feed.xml` exists, unless `--force`), then `parse_feeds()` parses the saved file. Always rewrites its outputs; filenames come out the same because they're hashes of the guid. |
| `s2_download.py` | `episodes.json` | `raw_transcripts/{filename}.vtt` or `audio/{filename}.{mp3,m4a}` | Podcast name is positional (`s2_download.py rosepod`); `--podcast` also works. Skip if `transcripts/{filename}.json` exists, then if the VTT or audio is already there. VTT if `vtt_url`, else audio (extension from `audio_type`). No URL: warn, count, continue. |
| `s3_transcribe.py` | raw VTT or audio | `transcripts/{filename}.json` | The slow one. Also `--whisper-only`. Rerunning refreshes every transcript's header from `episodes.json` (no Whisper). |
| `s4_chunk.py` | `transcripts/` | `chunks/{size}/{filename}.json` | `--size 500` or `1000`. Seconds for everything. |
| `s5_index.py` | `chunks/{size}/`, `episodes.json` | `data/chromadb/`, collection `chunks_{size}` | ~10 min for 70k chunks on CPU. `--force` deletes and rebuilds the collection. |
| `s6_search.py` | ChromaDB | terminal | See below. |

Use only the standard library where we can: `urllib` and `xml.etree.ElementTree` for feeds, plain Python for chunking.

## Details that are easy to get wrong

**s1**
- `fetch_feeds()` saves each feed as `data/{folder_name}/feed.xml`, the server's exact bytes. A feed that is already saved isn't downloaded again unless you pass `--force`, so a plain run re-parses without the network. `parse_feeds()` reads only the saved files.
- Each episode's `filename` is the guid hash from the root `CLAUDE.md`. It names every file for that episode in every later stage.
- Skip episodes with a missing or duplicate guid, and print a warning for each. Skip trailers (`<itunes:episodeType>trailer`); keep bonus episodes.
- `<itunes:duration>` comes as plain seconds (`4536`) or `HH:MM:SS` (`00:15:55`); `parse_duration()` handles both.
- Descriptions are stored as plain text (HTML stripped).
- `vtt_url` comes from `<podcast:transcript type="text/vtt">`; it is `null` when absent. Only VTT is supported (not SRT, JSON, HTML or plain text) unless we decide to add a converter.
- `audio_type` matters: Story@Rose's audio is `.m4a`, not `.mp3`.

**s2**
- "Already downloaded" means `raw_transcripts/{filename}.vtt` or any `audio/{filename}.*` that is **not** a `.part` file.
- Complete means the stream ended and the size matches `Content-Length` (when sent). A VTT must also start with `WEBVTT`. Otherwise the `.part` file is deleted and the episode counts as failed.
- `--limit N` counts only files actually downloaded, taken round-robin over the podcasts, oldest first within each.

**s3**
- Output: `{guid, title, source, segments: [{start, end, text}]}`, where `source` is `feed_vtt` or `whisper`. **No speakers**: the `<v NAME>` tags are dropped. Both paths produce the identical shape; nothing downstream knows which was used. Written via a `.part` file, then renamed.
- VTT: strip all markup; split long cues into sentences of at most 300 characters, sharing the cue's time span in proportion to each piece's length.
- Whisper only runs when there's no VTT: `faster-whisper`, `large-v3-turbo`, `language="en"`, `vad_filter=True`, `condition_on_previous_text=False`. Device order cuda, mps, cpu; a device counts as working only if it also transcribes `hello_world.wav`, else the next is tried.
- Header first: `Podcast episode title: …`, then `Podcast episode description: …` (long descriptions split into lines of at most 300 characters), text only, `start = end = 0`.
- Ctrl-C stops the run, and the summary table still prints. (Not yet "finish the current episode first": a Ctrl-C during Whisper interrupts it, and nothing half-written is left because of the `.part` rename.)
- Flags: optional podcast name (positional or `--podcast`), `--limit N`, `--force`. No `--whisper-only` yet.
- An episode with an existing transcript is skipped, so `--force` is the only way to refresh a header. The "rerunning refreshes headers" idea in the table above is not implemented.
- Benchmark a few episodes with `--limit` before a full run, then hand the full-run command to a human; it can take a day. Put logs in `data/logs/`.

**s4**
- `chunk_segments(segments, size, overlap)` returns `(first, last)` segment-index pairs: add whole segments until the next would pass `size`, then back up about `overlap` characters of whole segments.
- Sizes are characters, not tokens. Overlap: 100 for size 500, 150 for size 1000.
- The header is chunked on its own, so chunk `000` never mixes title and talk.
- Chunk: `{id, folder_name, filename, text, start, end, segment_first, segment_last}`, `id = {folder_name}/{filename}/{NNN}`.

**s5**
- `chromadb.PersistentClient(path="data/chromadb")`, `get_or_create_collection("chunks_{size}", configuration={"hnsw": {"space": "cosine"}})`. Use Chroma's built-in `all-MiniLM-L6-v2` (ONNX; no PyTorch).
- Skip an episode if its first chunk ID is already in the collection.
- Metadata per chunk: `folder_name, filename, start, end, title, date, audio_url`. Scalars only.

**s6**
- Flags: `-k 5`, `--podcast`, `--filename`, `--size`, `--distinct/--no-distinct` (`argparse.BooleanOptionalAction`, never `type=bool`). No query: interactive loop.
- Distinct (default): query 10× `k`, keep the best chunk per episode.
- `search()` returns plain dicts (`text, similarity, folder_name, title, filename, start, play_url, …`) so Phase 1 can copy it and return them as JSON. `play_url = audio_url + "#t=" + int(start)`.
- `similarity = 1 − distance`. Don't compare scores across the two collections; compare whether results are right.

## Done means

- 2+ podcasts, 200+ episodes of timestamped text, both chunk sizes indexed.
- Five questions we wrote, run against both sizes, with notes on which size wins and why.
- A running list of search misses (queries that should have worked). It becomes the evaluation set in Lab 2.

## Status (last updated 2026-12-15)

s1 and s2 are done. **s3_transcribe.py is built and tested piece by piece; the full run has not been done.** We built it a little at a time so a human could read the code as it appeared (keep doing that for new code: small additions, then stop and ask).

How it works: `main()` picks the podcasts, `plan_podcast()` turns every episode into a *job* (has a VTT or finished audio, and no transcript yet, or `--force`) or a *non-job* with a reason, then `print_plan`, `print_estimate`, `load_whisper_model` (only if some job needs audio), `transcribe_job` per job, `print_summary`. The job and non-job shapes are in a comment above `choose_podcasts`.

Tested: the VTT path on three tech-wont-save-us episodes and the Whisper path on rosepod episodes (20 minutes of audio took about 2 minutes on this Mac with `mps`). Not tested: a run mixing both paths, Ctrl-C partway through, the cuda and cpu fallbacks.

Known gaps and open questions:
- Decided (2026-12-15): keep the header segments (title and description at the start of `segments`, text only, `start = end = 0`), as the root CLAUDE.md says. s4 chunks them on their own.
- Run it with `.venv/bin/python` when any job needs Whisper: the default `python` has no `faster-whisper` and fails with a traceback in `load_whisper_model`. VTT-only runs work with any Python.
- Ctrl-C: see the s3 notes above.
- No log file: for a long run, redirect, e.g. `.venv/bin/python phase_0_command_line_search/s3_transcribe.py 2>&1 | tee data/logs/s3.log`.
- Only `tech-wont-save-us` (4 VTTs) and `rosepod` (9 mp3s) are downloaded so far. The other podcasts need `s2_download.py` before s3 has anything to do for them.
- `data/*/transcripts/` is committed, so the test transcripts (3 in `tech-wont-save-us`, 3 in `rosepod`) will show up in `git status`. They're valid new-format files; keep them or delete them before committing.

Next: run `s3_transcribe.py` on one more podcast after `s2_download.py` (a human starts the long Whisper run), then write `s4_chunk.py`.
