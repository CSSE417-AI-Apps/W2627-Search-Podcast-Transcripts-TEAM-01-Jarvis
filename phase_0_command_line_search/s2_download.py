"""Stage 2: download each episode's VTT transcript, or its audio when the feed has no VTT.

For each episode in data/{folder_name}/episodes.json, saves raw_transcripts/{filename}.vtt if the
episode has a vtt_url, otherwise audio/{filename}.{ext} (ext from audio_type). An episode is skipped
when its transcript (transcripts/{filename}.json) or its audio/VTT file already exists, unless you
pass --force. Podcasts always come from data/podcasts.json.

Run from the repo root:
    python phase_0_command_line_search/s2_download.py                  # every podcast
    python phase_0_command_line_search/s2_download.py rosepod         # only rosepod
    python phase_0_command_line_search/s2_download.py --limit 5       # 5 episodes in total
    python phase_0_command_line_search/s2_download.py --force         # download again
"""

import argparse
import json
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"
USER_AGENT = "podcast-transcript-search/0.1"
TIMEOUT_SECONDS = 60

# audio_type (MIME type from the feed) -> file extension
AUDIO_EXTENSIONS = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}


def main():
    """Pick the podcasts, scan for work (no network), apply --limit, download, then summarize."""
    parser = argparse.ArgumentParser(description="Download each episode's VTT transcript, or its audio if there is no VTT.")
    parser.add_argument("podcast", nargs="?", help="folder_name of one podcast to download (default: every podcast in podcasts.json)")
    parser.add_argument("--limit", type=int, metavar="N", help="download only N episodes in total, spread over the podcasts")
    parser.add_argument("--force", action="store_true", help="download again even if the file or the transcript already exists")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")

    podcasts = load_podcasts()
    if args.podcast:
        names = [p["folder_name"] for p in podcasts]
        if args.podcast not in names:
            print(f"Unknown podcast '{args.podcast}'. Valid names: {', '.join(names)}")
            sys.exit(1)
        podcasts = [p for p in podcasts if p["folder_name"] == args.podcast]

    start = time.time()
    stats = {}  # folder_name -> {"episodes", "downloaded", "skipped", "failed"}
    pending = {}  # folder_name -> list of jobs still to download
    for podcast in podcasts:
        name = podcast["folder_name"]
        stats[name] = {"episodes": 0, "downloaded": 0, "skipped": 0, "failed": 0}
        pending[name] = scan_podcast(name, stats[name], args.force)

    jobs = pick_jobs(pending, args.limit)
    total_bytes = download_jobs(jobs, stats)
    print_summary(stats, time.time() - start, total_bytes)


def scan_podcast(name, stats, force):
    """Return the jobs (folder_name, episode, url, path) to download for one podcast.

    Fills in stats["episodes"] and counts skipped episodes and episodes with no URL.
    Makes no network calls.
    """
    episodes_path = DATA_DIR / name / "episodes.json"
    if not episodes_path.exists():
        print(f"{name}: no {episodes_path}, run s1_discover.py first")
        return []
    with open(episodes_path, encoding="utf-8") as f:
        episodes = json.load(f)
    stats["episodes"] = len(episodes)

    jobs = []
    for episode in episodes:
        if not force and already_done(name, episode["filename"]):
            stats["skipped"] += 1
            continue
        if episode.get("vtt_url"):
            url = episode["vtt_url"]
            path = DATA_DIR / name / "raw_transcripts" / f"{episode['filename']}.vtt"
        elif episode.get("audio_url"):
            url = episode["audio_url"]
            path = DATA_DIR / name / "audio" / f"{episode['filename']}{audio_extension(episode)}"
        else:
            print(f"  WARNING: {name}: no vtt_url or audio_url for {episode['filename']}: {episode['title']}")
            stats["failed"] += 1
            continue
        jobs.append((name, episode, url, path))
    return jobs


def already_done(name, filename):
    """True if the episode has a transcript, or its audio or VTT is already downloaded."""
    folder = DATA_DIR / name
    if (folder / "transcripts" / f"{filename}.json").exists():
        return True
    if (folder / "raw_transcripts" / f"{filename}.vtt").exists():
        return True
    audio_folder = folder / "audio"
    if audio_folder.is_dir():
        # Not *.part: an unfinished download doesn't count. "{filename}.*" would match "{filename}.mp3.part".
        return any(p.suffix != ".part" for p in audio_folder.glob(f"{filename}.*"))
    return False


def audio_extension(episode):
    """Return the file extension (with dot) for an episode's audio, from audio_type."""
    audio_type = (episode.get("audio_type") or "").split(";")[0].strip().lower()
    if audio_type in AUDIO_EXTENSIONS:
        return AUDIO_EXTENSIONS[audio_type]
    suffix = Path(urlparse(episode["audio_url"]).path).suffix.lower()
    return suffix if 2 <= len(suffix) <= 5 else ".mp3"


def pick_jobs(pending, limit):
    """Return the jobs to run. Without a limit, all of them. With one, take jobs round-robin
    (one per podcast, in podcasts.json order, then again) until limit jobs are chosen."""
    if limit is None:
        return [job for jobs in pending.values() for job in jobs]
    queues = [list(jobs) for jobs in pending.values()]
    chosen = []
    while len(chosen) < limit and any(queues):
        for queue in queues:
            if queue and len(chosen) < limit:
                chosen.append(queue.pop(0))
    return chosen


def download_jobs(jobs, stats):
    """Download each job, printing progress. A failure is printed and counted, never raised.

    Returns the total bytes downloaded.
    """
    total_bytes = 0
    for i, (name, episode, url, path) in enumerate(jobs, start=1):
        label = f"[{i}/{len(jobs)}] {name} {path.relative_to(DATA_DIR / name)}"
        began = time.time()
        try:
            size = download(url, path)
        except Exception as e:
            print(f"{label} FAILED: {e}")
            stats[name]["failed"] += 1
            continue
        stats[name]["downloaded"] += 1
        total_bytes += size
        print(f"{label} {size / 1e6:,.1f} MB in {time.time() - began:.1f}s")
    return total_bytes


def print_summary(stats, seconds, total_bytes):
    """Print one row per podcast, then total run time and GB downloaded."""
    print()
    print(f"{'Podcast':<22}{'Episodes':>9}{'Downloaded':>12}{'Skipped':>9}{'Failed':>8}")
    for name, s in stats.items():
        print(f"{name:<22}{s['episodes']:>9}{s['downloaded']:>12}{s['skipped']:>9}{s['failed']:>8}")
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    print()
    print(f"Total run time: {hours}h {minutes:02d}m {secs:02d}s")
    print(f"Total downloaded: {total_bytes / 1e9:.2f} GB")


def load_podcasts():
    """Read the list of podcasts from podcasts.json."""
    with open(PODCASTS_FILE, encoding="utf-8") as f:
        return json.load(f)


def download(url, path):
    """Stream url to {path}.part, then rename to path once complete. Returns the byte count."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part_path = path.with_name(path.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        with open(part_path, "wb") as f:
            shutil.copyfileobj(response, f)
    os.replace(part_path, path)
    return path.stat().st_size


if __name__ == "__main__":
    main()
