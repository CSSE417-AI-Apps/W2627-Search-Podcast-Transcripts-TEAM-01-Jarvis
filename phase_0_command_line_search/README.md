# Phase 0: Command-line podcast search

Run every script from the **repo root**, by path.

## `s2_download.py`: download VTTs and audio

For each episode in `data/{folder_name}/episodes.json`, it downloads the feed's VTT transcript to `raw_transcripts/{filename}.vtt` if there is one. Otherwise it downloads the audio to `audio/{filename}.mp3` (or `.m4a`, based on `audio_type`). Both folders are gitignored.

Run `s1_discover.py` first, so every podcast has an `episodes.json`.

```
python phase_0_command_line_search/s2_download.py [PODCAST] [--limit N] [--force] [--audio-only | --transcripts-only]
```

| Option | What it does |
|---|---|
| `PODCAST` | The `folder_name` of one podcast in `data/podcasts.json`, e.g. `rosepod`. If you leave it out, every podcast in `podcasts.json` is downloaded. A name that isn't in `podcasts.json` prints the valid names. `--podcast PODCAST` works too. |
| `--limit N` | Download at most N files in total, taken in turn from each podcast. Episodes that are skipped don't count toward N. |
| `--force` | Download again even if the file or its transcript already exists. You rarely need this. |
| `--audio-only` | Download only audio (episodes with no VTT). |
| `--transcripts-only` | Download only VTTs, no audio. VTTs are small, so anyone can run this for every podcast. |

### It never redoes work

For each episode, in this order:

1. If `transcripts/{filename}.json` exists, the episode is done, so it is skipped. This is why you don't download Jon Stewart's audio after a teammate has merged its transcripts.
2. If its VTT or audio is already downloaded, it is skipped.
3. Otherwise, it downloads the VTT if there is one, or else the audio.

Each download goes to `{file}.part` and is renamed only when complete. If a run stops (Ctrl-C, Wi-Fi drops, the laptop sleeps), **run the same command again**. Finished files are skipped, and an unfinished one starts over.

When a download fails (bad URL, timeout), the script prints the error, counts it and goes on. A rerun tries it again.

### Examples

```
python phase_0_command_line_search/s2_download.py rosepod --limit 2      # a small test
python phase_0_command_line_search/s2_download.py story-at-rose --limit 3
python phase_0_command_line_search/s2_download.py --limit 5              # 5 files spread over all podcasts
python phase_0_command_line_search/s2_download.py --transcripts-only     # every podcast's VTTs
python phase_0_command_line_search/s2_download.py jon-stewart            # all of one podcast
```

At the end it prints a table with one row per podcast. The columns are episodes, downloaded this run, skipped (has a transcript / already downloaded), failed, no URL, and not this run (left out by `--limit` or `--audio-only`/`--transcripts-only`). Below the table it prints the run time and the GB downloaded.

### Long runs: downloading the podcasts you own

A podcast's audio can be several GB, which can take anywhere from minutes to an hour. Start the download, **plug in** and walk away. If it stops, run the same command again.

**Windows** (PowerShell). First keep the laptop awake: Settings → System → Power → set **sleep when plugged in** to **Never** (set it back when you're done). Then run:

```
python phase_0_command_line_search/s2_download.py jon-stewart
```

**Mac:** put `caffeinate -i` in front of the command. It keeps the Mac awake until the command ends; leave the lid open.

```
caffeinate -i python phase_0_command_line_search/s2_download.py jon-stewart
```

Nothing it downloads is committed. Audio and VTTs are gitignored, and only the transcripts from `s3_transcribe.py` get committed.
