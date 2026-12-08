"""Stage 1: download each podcast's RSS feed, then parse the saved file.

Writes data/{folder_name}/feed.xml, show.json and episodes.json.

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
"""

import hashlib
import json
import os
import shutil
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"
USER_AGENT = "podcast-transcript-search/0.1"
TIMEOUT_SECONDS = 60
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
PODCAST = "{https://podcastindex.org/namespace/1.0}"


def main():
    """Run each step for every podcast in podcasts.json."""
    fetch_feeds()
    parse_feeds()


def fetch_feeds():
    """Download every feed in podcasts.json and save the server's exact bytes as feed.xml."""
    for podcast in load_podcasts():
        feed_path = DATA_DIR / podcast["folder_name"] / "feed.xml"
        print(f"Fetching {podcast['title']} -> {feed_path}")
        try:
            size = download(podcast["feed_url"], feed_path)
        except Exception as e:
            print(f"  FAILED: {e}")
            continue
        print(f"  saved {size:,} bytes")


def parse_feeds():
    """Parse every saved feed.xml and write show.json and episodes.json next to it. No network."""
    for podcast in load_podcasts():
        folder = DATA_DIR / podcast["folder_name"]
        print(f"Parsing {folder / 'feed.xml'}")
        try:
            channel = ET.parse(folder / "feed.xml").getroot().find("channel")
            write_json(folder / "show.json", parse_show(channel))
            episodes = parse_episodes(channel)
            write_json(folder / "episodes.json", episodes)
            print(f"  {len(episodes)} episodes")
        except Exception as e:
            print(f"  FAILED: {e}")


def parse_show(channel):
    """Pick the show's fields out of <channel>. A missing or empty tag becomes None."""
    image = channel.find(ITUNES + "image")
    return {
        "title": clean_text(channel.findtext("title")),
        "image": None if image is None else image.get("href"),
        "link": clean_text(channel.findtext("link")),
        "description": strip_html(channel.findtext("description")),
    }


def parse_episodes(channel):
    """Return every <item> with a unique guid, oldest first."""
    episodes = []
    seen_guids = set()
    for item in channel.findall("item"):
        guid = clean_text(item.findtext("guid"))
        if guid is None or guid in seen_guids:
            problem = "missing guid" if guid is None else f"duplicate guid {guid}"
            print(f"  WARNING: skipping '{item.findtext('title')}': {problem}")
            continue
        seen_guids.add(guid)
        episodes.append(parse_episode(item, guid))
    episodes.sort(key=sort_key)
    return episodes


def parse_episode(item, guid):
    """Pick one episode's fields out of its <item>. A missing or empty tag becomes None."""
    enclosure = item.find("enclosure")
    audio = {} if enclosure is None else enclosure.attrib
    return {
        "guid": guid,
        "filename": hashlib.blake2b(guid.encode("utf-8"), digest_size=8).hexdigest(),
        "title": clean_text(item.findtext("title")),
        "date": parse_date(item.findtext("pubDate")),
        "description": strip_html(item.findtext("description")),
        "audio_url": audio.get("url"),
        "audio_type": audio.get("type"),
        "duration_seconds": parse_duration(item.findtext(ITUNES + "duration")),
        "vtt_url": find_vtt_url(item),
    }


def parse_date(text):
    """Convert an RSS date to ISO 8601, keeping the feed's UTC offset."""
    if clean_text(text) is None:
        return None
    date = parsedate_to_datetime(text.strip())
    if date.tzinfo is None:  # "-0000" parses without a timezone, but the time is UTC
        date = date.replace(tzinfo=timezone.utc)
    return date.isoformat()


def parse_duration(text):
    """Convert "5092", "14:57" or "00:14:57" to whole seconds."""
    if clean_text(text) is None:
        return None
    seconds = 0
    for part in text.strip().split(":"):
        seconds = seconds * 60 + float(part)
    return int(seconds)


def find_vtt_url(item):
    """Return the URL of the item's VTT transcript, or None."""
    for transcript in item.findall(PODCAST + "transcript"):
        if transcript.get("type") == "text/vtt":
            return transcript.get("url")
    return None


def sort_key(episode):
    """Order by moment in time (not by date string, since offsets differ). Undated goes first."""
    if episode["date"] is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(episode["date"])


def clean_text(text):
    """Trim surrounding whitespace. Returns None if nothing is left."""
    return (text or "").strip() or None


def strip_html(text):
    """Turn HTML into plain text, one line per paragraph. Returns None if nothing is left."""
    extractor = TextExtractor()
    extractor.feed(text or "")
    extractor.close()
    lines = (" ".join(line.split()) for line in "".join(extractor.parts).split("\n"))
    return clean_text("\n".join(line for line in lines if line))


class TextExtractor(HTMLParser):
    """Collect the text of an HTML fragment, with a newline at each block boundary."""

    BLOCK_TAGS = {"p", "br", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def write_json(path, data):
    """Write data as readable UTF-8 JSON, identical on every OS."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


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
