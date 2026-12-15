"""Stage 3: turn each episode's feed VTT, or its audio (with Whisper), into a timestamped transcript.

For each episode in data/{folder_name}/episodes.json, writes
    data/{folder_name}/transcripts/{filename}.json
        {"title": ..., "guid": ..., "source": "VTT" | "Whisper", "segments": [{start, end, text}, ...]}

The input is raw_transcripts/{filename}.vtt if s2 downloaded one, else audio/{filename}.*.
Whisper only runs when there is no VTT. Both paths give the same shape, so later stages
don't need to know which one was used. It is just the transcript: no speaker names and no
title/description header (s4 adds that from episodes.json). start and end are whole seconds,
and no segment is over 300 characters.

Never redoes work: an episode whose transcript exists is skipped (unless --force).
A transcript is written to {file}.part and renamed only when complete.
Ctrl-C finishes the current episode, then stops; press it again to stop at once.
Each run's log goes to data/logs/.

Run from the repo root:
    python phase_0_command_line_search/s3_transcribe.py                      # every podcast
    python phase_0_command_line_search/s3_transcribe.py rosepod --limit 3    # a small test
"""

import argparse
import html
import json
import os
import platform
import re
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"
LOGS_DIR = DATA_DIR / "logs"

MAX_SEGMENT_CHARS = 300  # a longer VTT cue or Whisper segment is split into pieces of at most this many characters

WHISPER_MODEL = "large-v3-turbo"
WHISPER_OPTIONS = {"language": "en", "vad_filter": True, "condition_on_previous_text": False}

COLUMNS = ["Episodes", "From VTT", "From Whisper", "Already done", "Not downloaded", "Failed", "Not this run"]

stop_requested = False  # set by the first Ctrl-C: finish the current episode, then stop
log_file = None  # this run's log in data/logs/, opened by main()


def main():
    """Plan the work for the chosen podcasts, transcribe it, then print a summary."""
    global log_file
    args = parse_args()
    started = time.monotonic()
    podcasts = choose_podcasts(args.podcast)

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"s3_transcribe_{datetime.now():%Y%m%d_%H%M%S}.log"
    log_file = open(log_path, "w", encoding="utf-8")
    log(f"s3_transcribe {' '.join(sys.argv[1:])}".rstrip())

    stats = {}
    jobs = []
    for podcast in podcasts:
        folder_name = podcast["folder_name"]
        stats[folder_name] = dict.fromkeys(COLUMNS, 0)
        jobs.extend(plan_podcast(folder_name, args.force, stats[folder_name]))

    todo = jobs[:args.limit] if args.limit else jobs  # --limit is for testing: just the first N jobs
    for job in jobs[len(todo):]:
        stats[job["folder_name"]]["Not this run"] += 1

    whisper_count = sum(1 for job in todo if job["source"] == "Whisper")
    log(f"\n{len(todo)} episode(s) to transcribe ({len(todo) - whisper_count} from VTT, {whisper_count} with Whisper).\n")

    signal.signal(signal.SIGINT, handle_ctrl_c)
    model = None
    stopped = False
    try:
        for i, job in enumerate(todo, start=1):
            if stop_requested:
                stopped = True
                break
            if job["source"] == "Whisper" and model is None:
                model = load_whisper(args.device)  # once, and only if some job needs it
            transcribe_one(job, i, len(todo), model, stats[job["folder_name"]])
    except KeyboardInterrupt:
        stopped = True
    if stopped:
        log("\nStopped (Ctrl-C). Run the same command again to pick up where it left off.")

    print_summary(stats, time.monotonic() - started)
    log(f"Log: {log_path}")
    log_file.close()
    if stopped:
        sys.exit(130)
    if any(s["Failed"] for s in stats.values()):
        sys.exit(1)


def parse_args():
    """Read the command line: an optional podcast name and the flags."""
    parser = argparse.ArgumentParser(
        description="Turn each episode's VTT, or its audio (with Whisper), into transcripts/{filename}.json.",
    )
    parser.add_argument("podcast", nargs="?", help="folder_name of one podcast in podcasts.json (default: all)")
    parser.add_argument("--podcast", dest="podcast_option", metavar="FOLDER_NAME", help="same as the positional name")
    parser.add_argument("--limit", type=int, metavar="N", help="transcribe only the first N episodes (for testing)")
    parser.add_argument("--force", action="store_true", help="transcribe again even if the transcript already exists")
    parser.add_argument("--device", choices=["auto", "cuda", "mps", "cpu"], default="auto",
                        help="where Whisper runs (default: auto, the best one that works)")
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


def log(message=""):
    """Print a message and add it to this run's log file."""
    print(message, flush=True)
    if log_file:
        log_file.write(message + "\n")
        log_file.flush()


def handle_ctrl_c(signum, frame):
    """First Ctrl-C: finish the current episode, then stop. Second Ctrl-C: stop now."""
    global stop_requested
    if stop_requested:
        raise KeyboardInterrupt
    stop_requested = True
    print("\nCtrl-C: finishing this episode, then stopping. Press Ctrl-C again to stop now.", flush=True)


def plan_podcast(folder_name, force, stats):
    """Return the jobs one podcast needs, in episodes.json order (oldest first): VTT if there is one, else audio."""
    folder = DATA_DIR / folder_name
    episodes_path = folder / "episodes.json"
    if not episodes_path.exists():
        log(f"{folder_name}: no {episodes_path}, run s1_discover.py first")
        return []
    with open(episodes_path, encoding="utf-8") as f:
        episodes = json.load(f)
    stats["Episodes"] = len(episodes)

    jobs = []
    for episode in episodes:
        filename = episode["filename"]
        transcript_path = folder / "transcripts" / f"{filename}.json"
        if transcript_path.exists() and not force:
            stats["Already done"] += 1
            continue
        vtt_path = folder / "raw_transcripts" / f"{filename}.vtt"
        audio_path = find_audio(folder, filename)
        if vtt_path.exists():
            source, input_path = "VTT", vtt_path
        elif audio_path:
            source, input_path = "Whisper", audio_path
        else:
            stats["Not downloaded"] += 1
            continue
        jobs.append({"folder_name": folder_name, "episode": episode, "source": source,
                     "input_path": input_path, "output_path": transcript_path})

    log(f"{folder_name}: {len(episodes)} episodes, {stats['Already done']} already transcribed, "
        f"{stats['Not downloaded']} not downloaded, {len(jobs)} to transcribe")
    return jobs


def find_audio(folder, filename):
    """Return the episode's downloaded audio file, or None. A .part file doesn't count."""
    for path in sorted((folder / "audio").glob(f"{filename}.*")):
        if not path.name.endswith(".part"):
            return path
    return None


def transcribe_one(job, number, total, model, stats):
    """Transcribe one episode from its VTT or audio, write its transcript, and count the result."""
    episode = job["episode"]
    title = episode["title"] if len(episode["title"]) <= 50 else episode["title"][:47] + "..."
    prefix = f"[{number}/{total}] {job['folder_name']}/{episode['filename']} {title}"
    started = time.monotonic()
    try:
        if job["source"] == "VTT":
            segments = parse_vtt(job["input_path"].read_text(encoding="utf-8-sig"))
            detail = ""
        else:
            print(f"{prefix} ... ", end="", flush=True)
            segments, audio_seconds = run_whisper(model, job["input_path"])
            seconds = time.monotonic() - started
            detail = f", {audio_seconds / 60:.0f} min of audio, {audio_seconds / max(seconds, 0.01):.1f}x real time"
        if not segments:
            raise ValueError("no transcript text")
        write_transcript(job["output_path"], episode, job["source"], segments)
    except KeyboardInterrupt:
        print()
        raise
    except Exception as e:
        print("\r", end="")
        log(f"{prefix} FAILED: {e}")
        stats["Failed"] += 1
        return
    seconds = time.monotonic() - started
    print("\r", end="")
    log(f"{prefix} {job['source']}: {len(segments)} segments in {seconds:.0f}s{detail}")
    stats["From VTT" if job["source"] == "VTT" else "From Whisper"] += 1


def parse_vtt(text):
    """Return the segments in a WebVTT file, [{start, end, text}] in order.

    Drops tags like <v SPEAKER_01> and decodes &amp;-style entities. A cue over MAX_SEGMENT_CHARS is split.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    segments = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip().split("\n")
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing is None:
            continue  # the WEBVTT header, a NOTE, STYLE or REGION block
        start_text, end_text = lines[timing].split("-->")[:2]
        cue_text = re.sub(r"<[^>]*>", "", " ".join(lines[timing + 1:]))  # <v NAME>, </v>, <c>, <i>, <00:01.000>
        cue_text = " ".join(html.unescape(cue_text).split())
        segments.extend(make_segments(parse_timestamp(start_text), parse_timestamp(end_text.split()[0]), cue_text))
    return segments


def parse_timestamp(text):
    """Return seconds from a VTT timestamp, HH:MM:SS.mmm or MM:SS.mmm."""
    parts = text.strip().split(":")
    seconds = float(parts[-1])
    for i, part in enumerate(reversed(parts[:-1])):
        seconds += int(part) * 60 ** (i + 1)
    return seconds


def make_segments(start, end, text):
    """Return the segments for one cue or Whisper segment, in whole seconds.

    Text over MAX_SEGMENT_CHARS is split (see split_text), and each piece gets a share of
    start..end in proportion to its length. Empty text gives no segments.
    """
    if not text:
        return []
    pieces = split_text(text, MAX_SEGMENT_CHARS)
    total = sum(len(piece) for piece in pieces)
    segments = []
    position = start
    for i, piece in enumerate(pieces):
        piece_end = end if i == len(pieces) - 1 else position + (end - start) * len(piece) / total
        segments.append({"start": round(position), "end": round(piece_end), "text": piece})
        position = piece_end
    return segments


def split_text(text, max_chars):
    """Split text into pieces of at most max_chars, between sentences where possible.

    Sentences are packed together while they fit; a sentence longer than max_chars is split between words.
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


def load_whisper(device):
    """Load the Whisper model on the best device that works: cuda, then mps, then cpu.

    Some failures (such as missing CUDA libraries) only show up when the model first runs,
    so each device is checked by transcribing a second of silence before it is used.
    """
    add_nvidia_dll_folders()
    import ctranslate2
    import numpy
    from faster_whisper import WhisperModel

    choices = {"cuda": ("cuda", "float16"), "mps": ("mps", "float16"), "cpu": ("cpu", "int8")}
    if device == "auto":
        devices = []
        if ctranslate2.get_cuda_device_count() > 0:
            devices.append(choices["cuda"])
        if platform.system() == "Darwin" and platform.machine() == "arm64":
            devices.append(choices["mps"])  # Apple silicon GPU; device="auto" in faster-whisper never picks it
        devices.append(choices["cpu"])
    else:
        devices = [choices[device]]

    for name, compute_type in devices:
        log(f"Loading Whisper {WHISPER_MODEL} on {name} ({compute_type}); the first run downloads it (~1.6 GB) ...")
        started = time.monotonic()
        try:
            model = WhisperModel(WHISPER_MODEL, device=name, compute_type=compute_type)
            list(model.transcribe(numpy.zeros(16000, dtype=numpy.float32), language="en")[0])
        except Exception as e:
            log(f"Whisper didn't work on {name} ({e}).")
            continue
        log(f"Loaded in {time.monotonic() - started:.0f}s.\n")
        return model
    raise RuntimeError("Whisper didn't work on any device")


def add_nvidia_dll_folders():
    """On Windows, let Whisper find the CUDA 12 libraries that pip installed into this venv.

    requirements.txt installs them (nvidia-cublas-cu12, nvidia-cudnn-cu12) into nvidia/*/bin,
    but ctranslate2 only searches PATH for them. This adds those folders to PATH for this run
    only: Windows and other programs never see the change.
    """
    if platform.system() != "Windows":
        return
    try:
        import nvidia  # the folder the nvidia-*-cu12 packages install into
    except ImportError:
        return  # not installed: cuda fails in load_whisper(), which moves on to the next device
    for base in nvidia.__path__:
        for bin_folder in sorted(Path(base).glob("*/bin")):
            os.environ["PATH"] = str(bin_folder) + os.pathsep + os.environ["PATH"]


def run_whisper(model, audio_path):
    """Transcribe one audio file. Returns (segments, audio length in seconds)."""
    raw_segments, info = model.transcribe(str(audio_path), **WHISPER_OPTIONS)
    segments = []
    for raw in raw_segments:  # a generator: Whisper does its work as we loop
        segments.extend(make_segments(raw.start, raw.end, raw.text.strip()))
        if info.duration:
            print(f"\r{audio_path.name} {100 * raw.end / info.duration:3.0f}% ", end="", flush=True)
    return segments, info.duration


def write_transcript(path, episode, source, segments):
    """Write the transcript JSON with one segment per line (readable git diffs), via {path}.part."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part_path = path.with_name(path.name + ".part")
    head = ", ".join(f"{json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}"
                     for key, value in [("title", episode["title"]), ("guid", episode["guid"]), ("source", source)])
    lines = ",\n".join(json.dumps(s, ensure_ascii=False) for s in segments)
    with open(part_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f'{{{head}, "segments": [\n{lines}\n]}}\n')
    part_path.replace(path)


def print_summary(stats, seconds):
    """Log one row per podcast with its counts, then the run time."""
    name_width = max([len("Podcast"), *(len(name) for name in stats)])
    widths = [len(c) for c in COLUMNS]
    log()
    log("  ".join(["Podcast".ljust(name_width), *COLUMNS]))
    log("  ".join(["-" * name_width, *("-" * w for w in widths)]))
    for name, row in stats.items():
        log("  ".join([name.ljust(name_width), *(str(row[c]).rjust(w) for c, w in zip(COLUMNS, widths))]))
    if len(stats) > 1:
        totals = [str(sum(row[c] for row in stats.values())).rjust(w) for c, w in zip(COLUMNS, widths)]
        log("  ".join(["TOTAL".ljust(name_width), *totals]))
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    log(f"\nRun time: {hours}:{minutes:02}:{secs:02}")


if __name__ == "__main__":
    main()
