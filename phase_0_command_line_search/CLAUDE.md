# Phase 0: Command-line podcast search

Working notes for Phase 0. The root `CLAUDE.md` has the folder and file names, data layout and pipeline conventions; this file adds the stage-by-stage details.

Goal: `python phase_0_command_line_search/s6_search.py "energy and water use of data centers"` returns the right episodes **and the right minute**, with a link that plays from there.

## Stages

Run every stage from the repo root by path (`python phase_0_command_line_search/s1_discover.py`). All of them skip finished work, and take `--limit N`, `--force` and `--podcast FOLDER_NAME` where they make sense.

| Script | Reads | Writes | Notes |
|---|---|---|---|
| `s1_discover.py` | `data/podcasts.json`, RSS feeds | `data/{folder_name}/feed.xml`, `show.json`, `episodes.json` | Cheap. Two steps: `fetch_feeds()` saves each feed (skipped if `feed.xml` exists, unless `--force`), then `parse_feeds()` parses the saved file. Always rewrites its outputs; filenames come out the same because they're hashes of the guid. |
| `s2_download.py` | `episodes.json` | `raw_transcripts/{filename}.vtt` or `audio/{filename}.{mp3,m4a}` | Podcast name is positional (`s2_download.py rosepod`); `--podcast` also works. Skip if `transcripts/{filename}.json` exists, then if the VTT or audio is already there. VTT if `vtt_url`, else audio (extension from `audio_type`). No URL: warn, count, continue. |
| `s3_transcribe.py` | raw VTT or audio | `transcripts/{filename}.json` | The slow one. Podcast name is positional, like s2. `--limit N` takes the first N jobs (no round-robin; it's for testing). |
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
- Output: `{title, guid, source, segments: [{start, end, text}]}`, where `source` is `VTT` or `Whisper`. Both paths produce the identical shape; nothing downstream needs to know which was used.
- Just the transcript: no speaker names and no title/description header lines. The episode's title and description stay in `episodes.json`.
- `start` and `end` are whole seconds (rounded).
- No segment is over 300 characters. A longer VTT cue or Whisper segment is split between sentences (between words if one sentence is too long), and each piece gets a share of its time in proportion to its length.
- VTT: drop tags like `<v SPEAKER_01>` and decode `&amp;`-style entities.
- Whisper only runs when there's no VTT: `faster-whisper`, `large-v3-turbo`, `language="en"`, `vad_filter=True`, `condition_on_previous_text=False`. Load the model once, and only if some job needs it. Device, best first: `cuda`/`float16` (NVIDIA, needs the CUDA 12 libraries), `mps`/`float16` (Apple silicon), `cpu`/`int8`.
- Ctrl-C finishes the current episode, then stops.
- Benchmark a few episodes with `--limit` before a full run, then hand the full-run command to a human; it can take a day. Put logs in `data/logs/`.

**s4**
- `chunk_segments(segments, size, overlap)` returns `(first, last)` segment-index pairs: add whole segments until the next would pass `size`, then back up at least `overlap` characters of whole segments (less only if the next segment wouldn't fit). Every chunk moves forward.
- Sizes are characters, not tokens. Overlap: 100 for size 500, 150 for size 1000.
- Transcripts have no header, so s4 adds header lines from `episodes.json` before chunking: `Podcast episode title: …`, then `Podcast episode description: …` (long descriptions: more lines of at most 300 characters), `start = end = 0`. The header is chunked on its own, so chunk `000` never mixes title and talk.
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
