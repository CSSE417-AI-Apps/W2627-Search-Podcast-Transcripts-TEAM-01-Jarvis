"""Stage 2: download each episode's VTT transcript from the feed, or its audio when there is no VTT.

For each episode in data/{folder_name}/episodes.json, writes either
    data/{folder_name}/raw_transcripts/{filename}.vtt          (when the episode has a vtt_url)
    data/{folder_name}/audio/{filename}.{mp3,m4a,...}          (otherwise; extension from audio_type)

Never redoes work: an episode is skipped if transcripts/{filename}.json exists, or if its VTT or
audio is already downloaded. Downloads stream to {file}.part and are renamed only when complete,
so an interrupted run never leaves a file that looks finished. Just run the same command again.

The list of podcasts always comes from data/podcasts.json (never from the folders in data/).

Run from the repo root:
    python phase_0_command_line_search/s2_download.py                       # every podcast
    python phase_0_command_line_search/s2_download.py rosepod               # one podcast
    python phase_0_command_line_search/s2_download.py rosepod --limit 2     # a small test
    python phase_0_command_line_search/s2_download.py --transcripts-only    # only VTTs, no audio
"""

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"
USER_AGENT = "podcast-transcript-search/0.1"
TIMEOUT_SECONDS = 60
CHUNK_BYTES = 1024 * 1024

# audio_type (MIME type as the feed gives it) -> file extension.
AUDIO_EXTENSIONS = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/mp4": "m4a",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}

COLUMNS = ["Episodes", "Downloaded", "Has transcript", "Already downloaded", "Failed", "No URL", "Not this run"]


def main():
    """Plan the downloads for the chosen podcasts, download them, then print a summary."""
    args = parse_args()
    started = time.monotonic()
    podcasts = choose_podcasts(args.podcast)

    stats = {}
    queues = []
    for podcast in podcasts:
        folder_name = podcast["folder_name"]
        stats[folder_name] = dict.fromkeys(COLUMNS, 0)
        queues.append(plan_podcast(folder_name, args, stats[folder_name]))

    todo = pick_downloads(queues, args.limit)
    for folder_name, queue in zip(stats, queues):
        stats[folder_name]["Not this run"] = len(queue) - sum(1 for item in todo if item["folder_name"] == folder_name)

    print(f"\n{len(todo)} file(s) to download.\n")
    total_bytes = 0
    stopped = False
    try:
        for i, item in enumerate(todo, start=1):
            total_bytes += download_one(item, i, len(todo), stats[item["folder_name"]])
    except KeyboardInterrupt:
        stopped = True
        print("\n\nStopped (Ctrl-C). Run the same command again to pick up where it left off.")

    print_summary(stats, total_bytes, time.monotonic() - started)
    if stopped:
        sys.exit(130)
    if any(s["Failed"] for s in stats.values()):
        sys.exit(1)


def parse_args():
    """Read the command line: an optional podcast name and the flags."""
    parser = argparse.ArgumentParser(
        description="Download each episode's VTT transcript, or its audio when there is no VTT.",
    )
    parser.add_argument("podcast", nargs="?", help="folder_name of one podcast in podcasts.json (default: all)")
    parser.add_argument("--podcast", dest="podcast_option", metavar="FOLDER_NAME", help="same as the positional name")
    parser.add_argument("--limit", type=int, metavar="N", help="download at most N files in total, spread over the podcasts")
    parser.add_argument("--force", action="store_true", help="download again even if the file or transcript already exists")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--audio-only", action="store_true", help="download only audio (episodes with no VTT)")
    only.add_argument("--transcripts-only", action="store_true", help="download only VTT transcripts from the feed, no audio")
    args = parser.parse_args()

    if args.podcast and args.podcast_option and args.podcast != args.podcast_option:
        parser.error(f"two different podcasts given: {args.podcast} and {args.podcast_option}")
    args.podcast = args.podcast or args.podcast_option
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be 1 or more")
    return args


def choose_podcasts(name):
    """Return the podcasts to download from podcasts.json: all of them, or only the one named.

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


def plan_podcast(folder_name, args, stats):
    """Return the list of downloads one podcast needs, in episodes.json order (oldest first).

    Counts episodes skipped because they're done or already downloaded, and episodes with no URL.
    """
    folder = DATA_DIR / folder_name
    episodes_path = folder / "episodes.json"
    if not episodes_path.exists():
        print(f"{folder_name}: no {episodes_path}, run s1_discover.py first")
        return []
    with open(episodes_path, encoding="utf-8") as f:
        episodes = json.load(f)
    stats["Episodes"] = len(episodes)

    queue = []
    for episode in episodes:
        filename = episode["filename"]
        if not args.force:
            if (folder / "transcripts" / f"{filename}.json").exists():
                stats["Has transcript"] += 1
                continue
            if already_downloaded(folder, filename):
                stats["Already downloaded"] += 1
                continue

        if episode.get("vtt_url"):
            kind, url, path = "vtt", episode["vtt_url"], folder / "raw_transcripts" / f"{filename}.vtt"
        elif episode.get("audio_url"):
            extension = audio_extension(episode)
            kind, url = "audio", episode["audio_url"]
            path = folder / "audio" / f"{filename}.{extension}" if extension else None
        else:
            print(f"  WARNING: {folder_name}/{filename} has no vtt_url and no audio_url: {episode['title']}")
            stats["No URL"] += 1
            continue

        if (args.audio_only and kind != "audio") or (args.transcripts_only and kind != "vtt"):
            continue
        queue.append({
            "folder_name": folder_name,
            "filename": filename,
            "title": episode["title"],
            "kind": kind,
            "url": url,
            "path": path,
            "audio_type": episode.get("audio_type"),
        })

    print(
        f"{folder_name}: {len(episodes)} episodes, {stats['Has transcript']} with a transcript, "
        f"{stats['Already downloaded']} already downloaded, {len(queue)} to download"
    )
    return queue


def already_downloaded(folder, filename):
    """True if the episode's VTT or audio is already downloaded. A .part file doesn't count."""
    if (folder / "raw_transcripts" / f"{filename}.vtt").exists():
        return True
    audio_folder = folder / "audio"
    return any(not p.name.endswith(".part") for p in audio_folder.glob(f"{filename}.*"))


def audio_extension(episode):
    """Return the audio file extension from audio_type, or from the URL if audio_type is unknown.

    Returns None (and warns) if neither gives a known audio extension.
    """
    audio_type = (episode.get("audio_type") or "").split(";")[0].strip().lower()
    if audio_type in AUDIO_EXTENSIONS:
        return AUDIO_EXTENSIONS[audio_type]
    url_suffix = Path(urllib.parse.urlparse(episode["audio_url"]).path).suffix.lstrip(".").lower()
    if url_suffix in AUDIO_EXTENSIONS.values():
        print(f"  WARNING: {episode['filename']}: unknown audio_type {audio_type!r}, using .{url_suffix} from its URL")
        return url_suffix
    return None


def pick_downloads(queues, limit):
    """Return the downloads to do this run: all of them, or at most limit taken round-robin over the podcasts."""
    if limit is None:
        return [item for queue in queues for item in queue]
    picked = []
    position = 0
    while len(picked) < limit and any(position < len(queue) for queue in queues):
        for queue in queues:
            if position < len(queue) and len(picked) < limit:
                picked.append(queue[position])
        position += 1
    return picked


def download_one(item, number, total, stats):
    """Download one VTT or audio file, print a progress line, and count the result. Returns bytes downloaded."""
    title = item["title"] if len(item["title"]) <= 50 else item["title"][:47] + "..."
    print(f"[{number}/{total}] {item['folder_name']}/{item['filename']} {item['kind']:5} {title} ... ", end="", flush=True)
    if item["path"] is None:
        print(f"FAILED: unknown audio_type {item['audio_type']!r} and no audio extension in the URL")
        stats["Failed"] += 1
        return 0

    started = time.monotonic()
    try:
        size = download(item["url"], item["path"], check_vtt=item["kind"] == "vtt")
    except KeyboardInterrupt:
        raise
    except Exception as e:
        print(f"FAILED: {e}")
        stats["Failed"] += 1
        return 0
    seconds = time.monotonic() - started
    shown = f"{size / 1e6:,.1f} MB" if size >= 1e6 else f"{size / 1e3:,.0f} KB"
    print(f"{shown} in {seconds:.0f}s")
    stats["Downloaded"] += 1
    return size


def download(url, path, check_vtt=False):
    """Stream url to {path}.part, then rename to path once complete. Returns the byte count.

    Complete means the stream ended and, if the server sent Content-Length, the size matches.
    With check_vtt, the file must also start with WEBVTT (not an HTML error page).
    On any failure (or Ctrl-C) the .part file is deleted, so a rerun starts that file over.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    part_path = path.with_name(path.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            expected = response.headers.get("Content-Length")
            size = 0
            with open(part_path, "wb") as f:
                while chunk := response.read(CHUNK_BYTES):
                    f.write(chunk)
                    size += len(chunk)
        if expected is not None and size != int(expected):
            raise OSError(f"incomplete: got {size:,} of {int(expected):,} bytes")
        if check_vtt:
            with open(part_path, "rb") as f:
                start = f.read(16).lstrip(b"\xef\xbb\xbf").lstrip()
            if not start.startswith(b"WEBVTT"):
                raise ValueError(f"not a VTT file (starts with {start[:16]!r})")
        part_path.replace(path)
        return size
    except BaseException:
        part_path.unlink(missing_ok=True)
        raise


def print_summary(stats, total_bytes, seconds):
    """Print one row per podcast with its counts, then the run time and GB downloaded."""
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
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    print(f"\nRun time: {hours}:{minutes:02}:{secs:02}    Downloaded: {total_bytes / 1e9:.2f} GB")


if __name__ == "__main__":
    main()
