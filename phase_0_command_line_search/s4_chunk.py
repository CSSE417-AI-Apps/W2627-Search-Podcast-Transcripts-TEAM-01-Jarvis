"""Stage 4: group each transcript's segments into overlapping chunks for search.

For each episode in data/{folder_name}/episodes.json that has a transcript, writes
    data/{folder_name}/chunks/{size}/{filename}.json
        [{id, folder_name, filename, text, start, end, segment_first, segment_last}, ...]

Sizes are characters, not tokens: 500 (100 overlap) and 1000 (150 overlap).
A chunk is whole segments joined by spaces, so start and end are exact. Segments are added
until the next one would pass the size; the next chunk then starts by repeating at least
the overlap's worth of whole segments from the end of the one before, as long as that
leaves room for at least one new segment. A segment longer than the size becomes a chunk
by itself (s3 caps segments at 300 characters, so this shouldn't happen; it is counted).

Header lines from episodes.json come first, at start = end = 0:
    Podcast episode title: ...
    Podcast episode description: ...   (a long one: more lines of at most 300 characters)
The header is chunked on its own, so no chunk mixes title and talk. Chunks are numbered
000, 001, ... through the header, then the transcript. segment_first and segment_last are
indices into the transcript's segments; they are null for header chunks.

Chunk IDs are {folder_name}/{filename}/{NNN}, the same on every rebuild.
Never redoes work: an episode whose chunk file exists is skipped (unless --force).
A chunk file is written to {file}.part and renamed only when complete.

Run from the repo root:
    python phase_0_command_line_search/s4_chunk.py                                  # every podcast, both sizes
    python phase_0_command_line_search/s4_chunk.py jon-stewart --size 500 --limit 3   # a small test
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"

OVERLAPS = {500: 100, 1000: 150}  # chunk size in characters: overlap in characters
MAX_HEADER_LINE_CHARS = 300  # a long description becomes several header lines of at most this many characters

COLUMNS = ["Episodes", "Chunked", "Already done", "No transcript", "Failed", "Not this run", "Chunks", "Oversize"]


def main():
    """Chunk every chosen podcast at every chosen size, then print a summary."""
    args = parse_args()
    started = time.monotonic()
    podcasts = choose_podcasts(args.podcast)
    sizes = [args.size] if args.size else sorted(OVERLAPS)

    for size in sizes:
        print(f"\n=== Size {size} (overlap {OVERLAPS[size]}) ===")
        stats = {}
        remaining = args.limit  # --limit counts episodes actually chunked, per size
        for podcast in podcasts:
            folder_name = podcast["folder_name"]
            stats[folder_name] = dict.fromkeys(COLUMNS, 0)
            remaining = chunk_podcast(folder_name, size, args.force, remaining, stats[folder_name])
        print_summary(stats)

    print(f"\nRun time: {time.monotonic() - started:.1f}s")


def parse_args():
    """Read the command line: an optional podcast name and the flags."""
    parser = argparse.ArgumentParser(
        description="Group each transcript's segments into overlapping chunks, chunks/{size}/{filename}.json.",
    )
    parser.add_argument("podcast", nargs="?", help="folder_name of one podcast in podcasts.json (default: all)")
    parser.add_argument("--podcast", dest="podcast_option", metavar="FOLDER_NAME", help="same as the positional name")
    parser.add_argument("--size", type=int, choices=sorted(OVERLAPS), help="chunk size in characters (default: both)")
    parser.add_argument("--limit", type=int, metavar="N", help="chunk only N episodes per size (for testing)")
    parser.add_argument("--force", action="store_true", help="chunk again even if the chunk file already exists")
    args = parser.parse_args()

    if args.podcast and args.podcast_option and args.podcast != args.podcast_option:
        parser.error(f"two different podcasts given: {args.podcast} and {args.podcast_option}")
    args.podcast = args.podcast or args.podcast_option
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be 1 or more")
    return args


def choose_podcasts(name):
    """Return the podcasts to work on from podcasts.json: all of them, or only the one named.

    A name that isn't in podcasts.json prints the valid names and exits.
    """
    with open(PODCASTS_FILE, encoding="utf-8") as f:
        podcasts = json.load(f)
    if name is None:
        return podcasts
    chosen = [p for p in podcasts if p["folder_name"] == name]
    if not chosen:
        print(f"'{name}' is not a folder_name in {PODCASTS_FILE}. Valid names:")
        for p in podcasts:
            print(f"  {p['folder_name']}")
        sys.exit(2)
    return chosen


def chunk_podcast(folder_name, size, force, remaining, stats):
    """Chunk one podcast's transcribed episodes at one size, oldest first.

    remaining is how many more episodes --limit allows (None: no limit); returns what is left of it.
    """
    folder = DATA_DIR / folder_name
    episodes_path = folder / "episodes.json"
    if not episodes_path.exists():
        print(f"{folder_name}: no {episodes_path}, run s1_discover.py first")
        return remaining
    with open(episodes_path, encoding="utf-8") as f:
        episodes = json.load(f)
    stats["Episodes"] = len(episodes)

    for episode in episodes:
        filename = episode["filename"]
        transcript_path = folder / "transcripts" / f"{filename}.json"
        chunks_path = folder / "chunks" / str(size) / f"{filename}.json"
        if not transcript_path.exists():
            stats["No transcript"] += 1
        elif chunks_path.exists() and not force:
            stats["Already done"] += 1
        elif remaining == 0:
            stats["Not this run"] += 1
        else:
            try:
                with open(transcript_path, encoding="utf-8") as f:
                    segments = json.load(f)["segments"]
                chunks, oversize = chunk_episode(folder_name, episode, segments, size)
                write_chunks(chunks_path, chunks)
            except Exception as e:
                print(f"{folder_name}/{filename} FAILED: {e}")
                stats["Failed"] += 1
                continue
            stats["Chunked"] += 1
            stats["Chunks"] += len(chunks)
            stats["Oversize"] += oversize
            if oversize:
                print(f"{folder_name}/{filename}: {oversize} segment(s) longer than {size} characters, each chunked alone")
            if remaining is not None:
                remaining -= 1
    return remaining


def chunk_episode(folder_name, episode, segments, size):
    """Return (chunks, number of oversize segments) for one episode: the header's chunks, then the transcript's."""
    overlap = OVERLAPS[size]
    header = header_segments(episode)
    chunks = []
    oversize = 0
    for part, offset in [(header, None), (segments, 0)]:
        oversize += sum(1 for s in part if len(s["text"]) > size)
        for first, last in chunk_segments(part, size, overlap):
            number = len(chunks)
            chunks.append({
                "id": f"{folder_name}/{episode['filename']}/{number:03}",
                "folder_name": folder_name,
                "filename": episode["filename"],
                "text": " ".join(s["text"] for s in part[first:last + 1]),
                "start": part[first]["start"],
                "end": part[last]["end"],
                "segment_first": None if offset is None else first,
                "segment_last": None if offset is None else last,
            })
    return chunks, oversize


def chunk_segments(segments, size, overlap):
    """Return (first, last) segment-index pairs, one per chunk.

    A chunk's length is its segments' text lengths plus one space between each. Segments are
    added until the next would pass size. The next chunk starts at overlap_start(). A segment
    longer than size is a chunk by itself.
    """
    lengths = [len(s["text"]) for s in segments]
    chunks = []
    first = 0
    while first < len(lengths):
        last = first
        length = lengths[first]
        while last + 1 < len(lengths) and length + 1 + lengths[last + 1] <= size:
            last += 1
            length += 1 + lengths[last]
        chunks.append((first, last))
        if last == len(lengths) - 1:
            break
        first = overlap_start(lengths, first, last, size, overlap)
    return chunks


def overlap_start(lengths, first, last, size, overlap):
    """Return where the chunk after (first, last) starts.

    Walk back from last over whole segments until they reach at least overlap characters,
    but stop before the repeated text would leave no room for segment last + 1, and never go
    back to first (so every chunk moves forward). Returns last + 1 when nothing fits (no overlap).
    """
    room = size - 1 - lengths[last + 1]  # characters the repeated segments may use
    start = last + 1
    carried = 0  # length of segments start..last joined by spaces
    while carried < overlap and start - 1 > first:
        longer = lengths[start - 1] + (1 + carried if carried else 0)
        if longer > room:
            break
        start -= 1
        carried = longer
    return start


def header_segments(episode):
    """Return the header lines for an episode as segments at start = end = 0: title, then description.

    Whitespace is collapsed. A description line over MAX_HEADER_LINE_CHARS is split into more lines.
    """
    lines = split_text("Podcast episode title: " + " ".join(episode["title"].split()), MAX_HEADER_LINE_CHARS)
    description = " ".join((episode.get("description") or "").split())
    if description:
        lines += split_text("Podcast episode description: " + description, MAX_HEADER_LINE_CHARS)
    return [{"start": 0, "end": 0, "text": line} for line in lines]


def split_text(text, max_chars):
    """Split text into pieces of at most max_chars, between sentences where possible.

    Sentences are packed together while they fit; a sentence longer than max_chars is split between words.
    (Same rule as split_text() in s3_transcribe.py.)
    """
    if len(text) <= max_chars:
        return [text]
    sentences = []
    for sentence in re.split(r"(?<=[.!?])[\"')\]]*\s+", text):
        while len(sentence) > max_chars:
            cut = sentence.rfind(" ", 0, max_chars + 1)
            cut = cut if cut > 0 else max_chars
            sentences.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            sentences.append(sentence)
    pieces = []
    for sentence in sentences:
        if pieces and len(pieces[-1]) + 1 + len(sentence) <= max_chars:
            pieces[-1] += " " + sentence
        else:
            pieces.append(sentence)
    return pieces


def write_chunks(path, chunks):
    """Write the chunks as a JSON list with one chunk per line, via {path}.part."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part_path = path.with_name(path.name + ".part")
    lines = ",\n".join(json.dumps(chunk, ensure_ascii=False) for chunk in chunks)
    with open(part_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"[\n{lines}\n]\n")
    part_path.replace(path)


def print_summary(stats):
    """Print one row per podcast with its counts, and a total row when there is more than one."""
    name_width = max([len("Podcast"), *(len(name) for name in stats)])
    widths = [len(c) for c in COLUMNS]
    print()
    print("  ".join(["Podcast".ljust(name_width), *COLUMNS]))
    print("  ".join(["-" * name_width, *("-" * w for w in widths)]))
    for name, row in stats.items():
        print("  ".join([name.ljust(name_width), *(str(row[c]).rjust(w) for c, w in zip(COLUMNS, widths))]))
    if len(stats) > 1:
        totals = [str(sum(row[c] for row in stats.values())).rjust(w) for c, w in zip(COLUMNS, widths)]
        print("  ".join(["TOTAL".ljust(name_width), *totals]))


if __name__ == "__main__":
    main()
