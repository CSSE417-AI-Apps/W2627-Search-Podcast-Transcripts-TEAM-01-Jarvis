"""Stage 3: turn each episode's VTT or audio into one transcript file.

Writes data/{folder_name}/transcripts/{filename}.json:
    {"guid": ..., "title": ..., "source": "feed_vtt" | "whisper", "segments": [{start, end, text}, ...]}

Skips an episode that already has a transcript.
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
from pathlib import Path

WHISPER_MODEL = "large-v3-turbo"


def main():
    """Transcribe the chosen podcasts' episodes."""
    args = parse_args()
    print(args)  # placeholder until the real work is added
    start_time = time.monotonic()
    podcasts = choose_podcasts(args.podcast)
    print(podcasts)
    jobs = []
    non_jobs = []
    for podcast in podcasts:
        plan_podcast(podcast['folder_name'], args.force, jobs, non_jobs)
    print_plan(podcasts, jobs, non_jobs)
    if args.limit is not None:
        jobs = jobs[:args.limit] # for testing run only the first N jobs
    print_estimate(jobs)
    whisper_model = load_whisper_model(jobs) # load the whisper model only if needed.
    try:
        for k in range(len(jobs)):
            transcribe_job(k, jobs, whisper_model)
    except KeyboardInterrupt:
        print("\nstopped with Ctrl-C")
    print_summary(podcasts, jobs, non_jobs, start_time)


# A job is one episode to transcribe. A non-job is one we won't, with its reason.
#
# job = {
#     "podcast": "rosepod",
#     "episode": {"guid": "1f41...", "filename": "1a47...", "title": "Why STEM?", ...},
#     "transcript_path": Path("data/rosepod/transcripts/1a4768e98f60b41e.json"),
#     "vtt_path": None,
#     "audio_path": Path("data/rosepod/audio/1a4768e98f60b41e.mp3"),
#     "status": "Not started",  # then "Done" or "Failed"
# }
# non_job = {"podcast": "rosepod", "episode": {...}, "reason": "No VTT or audio file"}


def choose_podcasts(name):
    """Return the podcasts from data/podcasts.json: all of them, or only the one named.

    A name that isn't in podcasts.json prints the valid names and exits.
    """
    with open("data/podcasts.json", encoding="utf-8") as f:
        podcasts = json.load(f)
    if name is None:
        return podcasts
    chosen = [p for p in podcasts if p["folder_name"] == name]
    if not chosen:
        print(f"'{name}' is not a folder_name in data/podcasts.json. Valid names:")
        for p in podcasts:
            print(f"  {p['folder_name']}")
        sys.exit(2)
    return chosen


def plan_podcast(folder_name, force, jobs, non_jobs):
    """Read one podcast's episodes.json and append a job or a non-job (with its reason) per episode.

    An episode that already has a transcript is a non-job unless force is set. A job has a
    vtt_path or an audio_path (never both: the VTT wins), and the other one is None.
    """
    folder = Path("data") / folder_name
    episodes_path = folder / "episodes.json"
    if not episodes_path.exists():
        print(f"{folder_name}: no {episodes_path}, run s1_discover.py first")
        return
    with open(episodes_path, encoding="utf-8") as f:
        episodes = json.load(f)

    for episode in episodes:
        filename = episode["filename"]
        transcript_path = folder / "transcripts" / f"{filename}.json"
        vtt_path = folder / "raw_transcripts" / f"{filename}.vtt"
        # A .part file is an unfinished download, so it doesn't count.
        audio_paths = [p for p in sorted((folder / "audio").glob(f"{filename}.*")) if p.suffix != ".part"]

        if transcript_path.exists() and not force:
            reason = "Already has a transcript"
        elif vtt_path.exists():
            audio_paths = []
            reason = None
        elif audio_paths:
            vtt_path = None
            reason = None
        else:
            reason = "No VTT or audio file (run s2_download.py)"

        if reason:
            non_jobs.append({"podcast": folder_name, "episode": episode, "reason": reason})
        else:
            jobs.append({
                "podcast": folder_name,
                "episode": episode,
                "transcript_path": transcript_path,
                "vtt_path": vtt_path if vtt_path and vtt_path.exists() else None,
                "audio_path": audio_paths[0] if audio_paths else None,
                "status": "Not started",
            })


def print_plan(podcasts, jobs, non_jobs):
    """Print how many jobs and non-jobs each podcast has, and the reasons for the non-jobs."""
    print("\nPlan:")
    for podcast in podcasts:
        name = podcast["folder_name"]
        podcast_jobs = [j for j in jobs if j["podcast"] == name]
        from_vtt = sum(1 for j in podcast_jobs if j["vtt_path"])
        print(f"  {name}: {len(podcast_jobs)} to transcribe ({from_vtt} from VTT, {len(podcast_jobs) - from_vtt} with Whisper)")
        reasons = {}
        for non_job in non_jobs:
            if non_job["podcast"] == name:
                reasons[non_job["reason"]] = reasons.get(non_job["reason"], 0) + 1
        for reason, count in reasons.items():
            print(f"      {count} skipped: {reason}")


def print_estimate(jobs):
    """Print a rough estimate of the time the jobs will take (VTT jobs: seconds; audio jobs: minutes).

    Rule of thumb: 1 second per VTT, and Whisper takes 0.1 times the episode's length (one Apple
    silicon benchmark: a 20-minute episode took 110 s). Other machines will differ a lot.
    """
    vtt_jobs = [j for j in jobs if j["vtt_path"]]
    whisper_jobs = [j for j in jobs if not j["vtt_path"]]
    audio_seconds = sum(j["episode"].get("duration_seconds") or 0 for j in whisper_jobs)
    vtt_estimate = len(vtt_jobs) * 1
    whisper_estimate = audio_seconds * 0.1
    print(f"\nEstimate for {len(jobs)} episode(s):")
    print(f"  {len(vtt_jobs)} from VTT: about {format_duration(vtt_estimate)}")
    print(f"  {len(whisper_jobs)} with Whisper ({format_duration(audio_seconds)} of audio): "
          f"about {format_duration(whisper_estimate)}")
    print(f"  Total: about {format_duration(vtt_estimate + whisper_estimate)}")


def format_duration(seconds):
    """Return seconds as a short string such as "45 s", "12 min" or "3 h 20 min"."""
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def load_whisper_model(jobs):
    """Load the Whisper model if any job needs audio transcription, else return None.

    Tries the best device first (cuda, then mps, then cpu) and falls back if one fails.
    A device counts as working only if it also transcribes hello_world.wav (as check_whisper.py does),
    because some fail only when they start to transcribe.
    """
    if not any(job["audio_path"] for job in jobs):
        return None

    # Imported here, so a run that only converts VTTs doesn't need faster-whisper installed.
    from faster_whisper import WhisperModel

    test_audio = Path(__file__).with_name("hello_world.wav")
    for device, compute_type in whisper_devices():
        try:
            print(f"\nLoading Whisper {WHISPER_MODEL} on {device} ({compute_type}) ...")
            model = WhisperModel(WHISPER_MODEL, device=device, compute_type=compute_type)
            if test_audio.exists():
                segments, _ = model.transcribe(str(test_audio), language="en")
                list(segments)  # Whisper does its work as the segments are read
            return model
        except Exception as error:
            print(f"Whisper didn't work on {device} ({error}).")
    sys.exit("Whisper didn't work on any device.")


def whisper_devices():
    """Return the (device, compute_type) pairs to try, best first. The CPU always works, so it is last."""
    import ctranslate2  # the engine faster-whisper runs on; installed with it

    devices = []
    if ctranslate2.get_cuda_device_count() > 0:
        devices.append(("cuda", "float16"))
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        # The Apple silicon GPU is experimental, and device="auto" never picks it, so ask by name.
        devices.append(("mps", "float16"))
    devices.append(("cpu", "int8"))
    return devices


def transcribe_job(k, jobs, whisper_model):
    """Do jobs[k]: convert its VTT or run Whisper on its audio, save the transcript, and set its status.

    A failure is printed and recorded in the job's status, so one bad episode never stops the run.
    """
    job = jobs[k]
    episode = job["episode"]
    method = "VTT" if job["vtt_path"] else "Whisper"
    print(f"[{k + 1}/{len(jobs)}] {job['podcast']}/{episode['filename']}  {episode['title'][:50]}  ({method}) ...", end=" ", flush=True)
    started = time.monotonic()
    try:
        if job["vtt_path"]:
            source, segments = "feed_vtt", segments_from_vtt(job["vtt_path"])
        else:
            source, segments = "whisper", segments_from_whisper(job["audio_path"], whisper_model)
        if not segments:
            raise ValueError("no speech found")
        save_transcript(job["transcript_path"], episode, source, header_segments(episode) + segments)
    except Exception as error:
        job["status"] = "Failed"
        print(f"FAILED: {error}")
        return
    job["status"] = "Done"
    print(f"{len(segments)} segments, {time.monotonic() - started:.1f}s")


MAX_SEGMENT_CHARS = 300  # the longest segment we write, and the longest line of the header


def header_segments(episode):
    """Return the segments every transcript starts with: the title, then the description.

    Text only, with start = end = 0. The description keeps its paragraphs as separate lines,
    and no line is longer than MAX_SEGMENT_CHARS.
    """
    lines = [f"Podcast episode title: {episode['title']}"]
    description_lines = []
    for paragraph in (episode.get("description") or "").splitlines():
        description_lines += split_text(paragraph, MAX_SEGMENT_CHARS)
    if description_lines:
        description_lines[0] = f"Podcast episode description: {description_lines[0]}"
    lines += description_lines
    texts = [piece for line in lines for piece in split_text(line, MAX_SEGMENT_CHARS)]  # the prefix may push a line over
    return [{"start": 0, "end": 0, "text": text} for text in texts]


def split_text(text, limit):
    """Split text into pieces of at most limit characters, at sentence ends where possible, else at spaces.

    Sentences are packed together while they fit, so short text stays in one piece.
    """
    text = " ".join(text.split())
    if not text:
        return []
    pieces = []
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        while len(sentence) > limit:  # one very long sentence: cut at the last space before the limit
            cut = sentence.rfind(" ", 0, limit + 1)
            cut = cut if cut > 0 else limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if not sentence:
            continue
        if current and len(current) + 1 + len(sentence) <= limit:
            current += " " + sentence
        else:
            if current:
                pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return pieces


def save_transcript(path, episode, source, segments):
    """Write the transcript to path via a .part file, so a crash never leaves a half-written transcript."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    transcript = {"guid": episode["guid"], "title": episode["title"], "source": source, "segments": segments}
    with open(part, "w", encoding="utf-8") as f:
        json.dump(transcript, f, ensure_ascii=False, indent=1)
    os.replace(part, path)


def segments_from_vtt(vtt_path):
    """Read a WebVTT file and return its segments: [{start, end, text}], in order, with no speakers.

    A cue longer than MAX_SEGMENT_CHARS is split into sentences, and the cue's time span is shared
    out in proportion to the length of each piece (the VTT only times the whole cue).
    """
    text = Path(vtt_path).read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    segments = []
    for block in text.split("\n\n"):  # a blank line ends each cue (and the header, NOTE and STYLE blocks)
        lines = block.strip().split("\n")
        for i, line in enumerate(lines):
            match = CUE_TIMES.search(line)  # an optional cue id may come first, so look for the timing line
            if match:
                start, end = vtt_seconds(match.group(1)), vtt_seconds(match.group(2))
                cue_text = clean_cue_text(" ".join(lines[i + 1:]))
                segments += split_cue(start, end, cue_text)
                break
    return segments


# A cue's timing line: "00:00:01.840 --> 00:00:06.719" (the hours are optional), maybe followed by settings.
CUE_TIMES = re.compile(r"((?:\d+:)?\d{1,2}:\d{2}[.,]\d{3})\s*-->\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{3})")


def vtt_seconds(timestamp):
    """Turn "01:02:03.456" or "02:03.456" into seconds (a float)."""
    seconds = 0.0
    for part in timestamp.replace(",", ".").split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def clean_cue_text(text):
    """Remove markup such as <v SPEAKER_00> and <i>, decode entities such as &amp;, and tidy the spaces."""
    text = re.sub(r"<[^>]*>", "", text)
    return " ".join(html.unescape(text).split())


def split_cue(start, end, text):
    """Return the segments for one cue: one if it is short enough, else one per piece of at most 300 characters."""
    pieces = split_text(text, MAX_SEGMENT_CHARS)
    total = sum(len(piece) for piece in pieces)
    segments = []
    done = 0
    for piece in pieces:
        piece_start = start + (end - start) * done / total
        done += len(piece)
        piece_end = start + (end - start) * done / total
        segments.append({"start": round(piece_start, 2), "end": round(piece_end, 2), "text": piece})
    return segments


def segments_from_whisper(audio_path, whisper_model):
    """Run Whisper on an audio file and return its segments: [{start, end, text}].

    Whisper's segments are sentence-sized already, but any longer than MAX_SEGMENT_CHARS are split.
    """
    whisper_segments, _ = whisper_model.transcribe(
        str(audio_path),
        language="en",                     # every show is English; skips language detection
        vad_filter=True,                   # skip silence and music: faster, fewer invented lines
        condition_on_previous_text=False,  # stops one mistake from repeating for minutes
    )
    segments = []
    for s in whisper_segments:  # Whisper does its work as this loop reads the segments
        text = " ".join(s.text.split())
        if text:
            segments += split_cue(s.start, s.end, text)
    return segments


def print_summary(podcasts, jobs, non_jobs, start_time):
    """Print a table of results per podcast (done, failed, skipped) and the time taken since start_time.

    "Not started" means the run stopped (Ctrl-C) before the job. Jobs cut off by --limit aren't in
    jobs at all, so they aren't counted. "Skipped" is the non-jobs (already done, or not downloaded yet).
    """
    columns = ["Done", "Failed", "Not started", "Skipped"]
    rows = {}
    for podcast in podcasts:
        name = podcast["folder_name"]
        statuses = [j["status"] for j in jobs if j["podcast"] == name]
        rows[name] = [
            statuses.count("Done"),
            statuses.count("Failed"),
            statuses.count("Not started"),
            sum(1 for n in non_jobs if n["podcast"] == name),
        ]
    rows["Total"] = [sum(row[i] for row in rows.values()) for i in range(len(columns))]

    name_width = max(len(name) for name in rows)
    print("\n" + " " * name_width + "  " + "  ".join(columns))
    for name, row in rows.items():
        print(f"{name:<{name_width}}  " + "  ".join(f"{value:>{len(column)}}" for value, column in zip(row, columns)))

    for job in jobs:
        if job["status"] == "Failed":
            print(f"Failed: {job['podcast']}/{job['episode']['filename']}  {job['episode']['title'][:50]}")
    print(f"\nDone in {format_duration(time.monotonic() - start_time)}.")


def parse_args():
    """Read the command line: an optional podcast name, --limit and --force."""
    parser = argparse.ArgumentParser(description="Turn each episode's VTT or audio into a transcript.")
    parser.add_argument("podcast", nargs="?", help="folder_name of one podcast in podcasts.json (default: all)")
    parser.add_argument("--podcast", dest="podcast_option", metavar="FOLDER_NAME", help="same as the positional name")
    parser.add_argument("--limit", type=int, metavar="N", help="transcribe at most N episodes")
    parser.add_argument("--force", action="store_true", help="redo episodes that already have a transcript")
    args = parser.parse_args()
    if args.podcast and args.podcast_option and args.podcast != args.podcast_option:
        parser.error(f"two different podcasts given: {args.podcast} and {args.podcast_option}")
    args.podcast = args.podcast or args.podcast_option
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be 1 or more")
    return args
 

if __name__ == "__main__":
    main()
