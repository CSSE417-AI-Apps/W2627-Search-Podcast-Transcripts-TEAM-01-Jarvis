# Decisions

Choices a teammate might otherwise undo, and why. Add new ones at the bottom.

- **Podcasts:** we started with Story@Rose. Suggested next: RosePod: Classes to Careers, Tech Won't Save Us, The Weekly Show with Jon Stewart and Good Hang with Amy Poehler. Rose Talks was dropped (YouTube only, no RSS audio). Tech Won't Save Us is on the list because it has VTT transcripts, so it tests the VTT path. The Weekly Show and Good Hang came from Vanessa's proposals (about 240 hours of audio, all Whisper). Sriram's SE Radio (~700 h) and Lex Fridman (~1,300 h) were held back for size.
- **Parsing:** standard library (`urllib` + `xml.etree`), no feedparser, so the XML stays visible.
- **Transcripts:** VTT only. The feed's JSON is word-level and 10× bigger; HTML has no timestamps.
- **Episode files are named by a hash of the guid, not a slug of the title.** Title slugs had to be saved and matched by guid, because an edited or repeated title could otherwise attach a committed transcript to the wrong episode. A hash of the guid is the same on every run with no saved state, so that bookkeeping is gone. The cost: you can't tell which episode a file is from its name; look up `filename` in `episodes.json`. If a podcast moves hosts and its guids change, its episodes get new filenames and need transcribing again (title slugs matched by guid had the same problem).
- **Audio keeps its original format** (`.mp3` or `.m4a`); `audio_type` tells `s2_download.py` the extension.
- **Discovery saves the raw feed.** `s1_discover.py` first saves each feed as `feed.xml` (the server's exact bytes, committed), then parses that file. Git diffs show what changed in a feed, teammates parse identical input, and parsing can be rerun without the network. It is one script with two functions, not two scripts and no flag: comment out `fetch_feeds()` to only re-parse.
- **`podcasts.json` uses `folder_name`, with no `enabled` field.** `show.json` has no folder name because the folder already says it. The show title appears in both `podcasts.json` (typed by hand, a label) and `show.json` (from the feed), and that's fine.
- **The RosePod `feed.xml` changes every run.** RedCircle stamps a render time in `<generator>`, so there is a one-line diff even when nothing else changed. We keep it: `feed.xml` stays the server's exact bytes.
- **Scripts run by path from the repo root** (`python phase_0_command_line_search/s4_chunk.py`), not `python -m`, so the VS Code Run button works.
- **Gemini is a "librarian":** it points listeners to where to listen, not what the answer is.
- **Whisper is `faster-whisper`** with `large-v3-turbo`, and only runs when a feed has no VTT.
- **Chunks are 500 characters (100 overlap) and 1000 (150 overlap).** Characters, not tokens. Both sizes are indexed so we can compare them.
- **`show.json` has `title`, `image`, `link` and `description`, with no `author`.** A missing tag is stored as `null`, so every file has the same keys.
