# Phase 0: Command-line podcast search

Spec: `docs/Phase_0_Chunking_and_Vector_Search.md`. These are working notes; the deck has the reasoning.

Goal: `python -m phase_0_command_line_search.s6_search "energy and water use of data centers"` returns the right episodes **and the right minute**, with a link that plays from there.

## Stages

Run every stage from the repo root. All of them skip finished work, and take `--limit N`, `--force` and `--podcast SLUG`.

| Script | Reads | Writes | Notes |
|---|---|---|---|
| `s1_discover` | `data/podcasts.json` (enabled only), RSS feeds | `data/{p}/episodes.json`, `show.json` | Cheap; always rewrites `episodes.json`, but keeps existing slugs (matched by `guid`). A second run reports "0 new". |
| `s2_download` | `episodes.json` | `raw_transcripts/{slug}.vtt` or `audio/{slug}.{mp3,m4a}` | Skip if `transcripts/{slug}.json` exists. VTT if `vtt_url`, else audio (extension from `audio_type`). No `audio_url`: warn, count, continue. Also `--audio-only`, `--transcripts-only`. |
| `s3_transcribe` | raw VTT or audio | `transcripts/{slug}.json` | The slow one. Also `--whisper-only`. Rerunning refreshes every transcript's header from `episodes.json` (no Whisper). |
| `s4_chunk` | `transcripts/` | `chunks/{size}/{slug}.json` | `--size 500` or `1000`. Seconds for everything. |
| `s5_index` | `chunks/{size}/`, `episodes.json` | `data/chromadb/`, collection `chunks_{size}` | ~10 min for 70k chunks on CPU. `--force` deletes and rebuilds the collection. |
| `s6_search` | ChromaDB | terminal | See below. |

Use only the standard library where the deck does: `urllib` and `xml.etree.ElementTree` for feeds, plain Python for chunking.

## Details that are easy to get wrong

**s1**
- Slug from the title: lowercase, hyphens, apostrophes dropped (including the curly `’`). It names every file for that episode in every later stage.
- `vtt_url` comes from `<podcast:transcript type="text/vtt">`; leave it out when absent. Only VTT is supported (not SRT, JSON, HTML or plain text) unless we decide to add a converter.
- Episode fields: `guid, slug, title, date, description, audio_url, audio_type, duration_seconds, vtt_url`.

**s3**
- Output: `{slug, source, segments: [{start, end, speaker, text}]}`, where `source` is `feed_vtt` or Whisper. Both paths produce the identical shape; nothing downstream knows which was used.
- VTT: keep speaker names from `<v NAME>`; split long cues into sentences of at most 300 characters.
- Whisper: `faster-whisper`, `large-v3-turbo`, `language="en"`, `vad_filter=True`, `condition_on_previous_text=False`. `speaker` is `null`.
- Header first: `Podcast episode title: …`, then `Podcast episode description: …` (long descriptions split into lines of at most 300 characters), speaker `Episode info`, `start = end = 0`.
- Ctrl-C finishes the current episode, then stops.

**s4**
- `chunk_segments(segments, size, overlap)` returns `(first, last)` segment-index pairs: add whole segments until the next would pass `size`, then back up about `overlap` characters of whole segments.
- Overlap: 100 for size 500, 150 for size 1000.
- The header is chunked on its own, so chunk `000` never mixes title and talk.
- Chunk: `{id, podcast, slug, text, start, end, segment_first, segment_last}`, `id = {podcast}/{slug}/{NNN}`.

**s5**
- `chromadb.PersistentClient(path="data/chromadb")`, `get_or_create_collection("chunks_{size}", configuration={"hnsw": {"space": "cosine"}})`. Use Chroma's built-in `all-MiniLM-L6-v2` (ONNX; no PyTorch).
- Skip an episode if its first chunk ID is already in the collection.
- Metadata per chunk: `podcast, slug, start, end, title, date, audio_url`. Scalars only.

**s6**
- Flags: `-k 5`, `--podcast`, `--slug`, `--size`, `--distinct/--no-distinct` (`argparse.BooleanOptionalAction`, never `type=bool`). No query: interactive loop.
- Distinct (default): query 10× `k`, keep the best chunk per episode.
- `search()` returns plain dicts (`text, similarity, podcast, title, slug, start, play_url, …`) so Phase 1 can return them as JSON. `play_url = audio_url + "#t=" + int(start)`.
- `similarity = 1 − distance`. Don't compare scores across the two collections; compare whether results are right.

## Whisper in WSL

s3's Whisper path runs in WSL with the NVIDIA GPU: `device="cuda"`, `compute_type="float16"`. It needs its own Linux venv (a Windows `.venv` won't work there). The VTT path and the other stages can run from Windows. Benchmark a few episodes with `--limit` before a full run, then hand the full-run command to a human; it can take a day. Put logs in `data/logs/` (gitignored).

## Done means

- 2+ podcasts, 200+ episodes of timestamped text, both chunk sizes indexed.
- Five questions we wrote, run against both sizes, with notes on which size wins and why.
- A running list of search misses (queries that should have worked). It becomes the evaluation set in Lab 2.
