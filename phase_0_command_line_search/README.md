# Phase 0: command-line search

## `s2_download.py`: download VTTs and audio

For each episode in `data/{folder_name}/episodes.json` it saves:

- `data/{folder_name}/raw_transcripts/{filename}.vtt` if the episode has a `vtt_url`, otherwise
- `data/{folder_name}/audio/{filename}.{ext}` (`.mp3`, `.m4a`, ... from the feed's `audio_type`).

Run `s1_discover.py` first so `episodes.json` exists. Run every command from the repo root.
The downloaded files are gitignored: they never show up in GitHub Desktop.

### Usage

```
python phase_0_command_line_search/s2_download.py [podcast] [--limit N] [--force]
```

| Argument | Meaning |
|---|---|
| `podcast` | Optional. One `folder_name` from `data/podcasts.json` (e.g. `rosepod`). Leave it out to download every podcast. A name that isn't in `podcasts.json` prints the valid names and stops. |
| `--limit N` | Download only N episodes **in total**. With no podcast name they are spread over the podcasts, one at a time in `podcasts.json` order. |
| `--force` | Download again even if the file, or the episode's transcript, already exists. Not for everyday use. |

### Examples

```
python phase_0_command_line_search/s2_download.py rosepod --limit 2     # small test
python phase_0_command_line_search/s2_download.py story-at-rose --limit 3
python phase_0_command_line_search/s2_download.py rosepod               # one whole podcast
python phase_0_command_line_search/s2_download.py                       # every podcast
python phase_0_command_line_search/s2_download.py rosepod --force       # download again
```

### What it skips

For each episode, in this order:

1. `transcripts/{filename}.json` exists: already transcribed, skip.
2. Its audio (`audio/{filename}.*`) or VTT (`raw_transcripts/{filename}.vtt`) already exists: skip.
3. Neither exists: download the VTT if there is a `vtt_url`, otherwise the audio.

Files are saved as `{name}.part` and renamed when complete, so an interrupted download never looks
finished. **If a run stops (Ctrl-C, sleep, Wi-Fi), run the same command again:** finished files are
skipped and the rest are retried. One bad episode never stops the run; failures are printed and
counted in the table.

### Output

A line per file, `[1/378] rosepod audio/1a4768e98f60b41e.mp3 19.3 MB in 1.7s` (the total is the
number of files this run will download), then a table per podcast (episodes, downloaded,
skipped, failed), the total run time and the total GB downloaded.

### Long runs

Audio is often several GB per podcast and can take from a few minutes to an hour. Start it, plug in, and walk away.

**Mac:** `caffeinate -i` keeps the Mac awake until the command ends (leave the lid open):

```
caffeinate -i python phase_0_command_line_search/s2_download.py rosepod
```

**Windows** (PowerShell): first set Settings → System → Power → sleep when plugged in to **Never**
(set it back when you're done), then:

```
python phase_0_command_line_search/s2_download.py rosepod
```
