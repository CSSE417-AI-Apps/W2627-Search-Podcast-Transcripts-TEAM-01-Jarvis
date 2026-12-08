"""Stage 1: download each podcast's RSS feed, then parse it into show.json and episodes.json.

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
"""

import hashlib
import html
import json
import os
import re
import shutil
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"
FEED_FILE = "feed.xml"
SHOW_FILE = "show.json"
EPISODES_FILE = "episodes.json"
USER_AGENT = "podcast-transcript-search/0.1"
TIMEOUT_SECONDS = 60
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
PODCAST = "{https://podcastindex.org/namespace/1.0}"


def main():
    """Run each step for every podcast in podcasts.json."""
    fetch_feeds()
    parse_feeds()


def fetch_feeds():
    """Download every feed in podcasts.json and save the server's exact bytes as feed.xml."""
    for podcast in load_podcasts():
        feed_path = DATA_DIR / podcast["folder_name"] / FEED_FILE
        print(f"Fetching {podcast['title']} -> {feed_path}")
        try:
            size = download(podcast["feed_url"], feed_path)
        except Exception as e:
            print(f"  FAILED: {e}")
            continue
        print(f"  saved {size:,} bytes")


def parse_feeds():
    """Parse every saved feed.xml (no network) and write show.json and episodes.json next to it."""
    for podcast in load_podcasts():
        folder = DATA_DIR / podcast["folder_name"]
        feed_path = folder / FEED_FILE
        if not feed_path.exists():
            print(f"Skipping {podcast['title']}: no {feed_path}")
            continue
        print(f"Parsing {feed_path}")
        channel = ET.parse(feed_path).getroot().find("channel")
        write_json(folder / SHOW_FILE, parse_show(channel, podcast))
        episodes = parse_episodes(channel)
        write_json(folder / EPISODES_FILE, episodes)
        with_vtt = sum(1 for e in episodes if e["vtt_url"])
        print(f"  {len(episodes)} episodes ({with_vtt} with VTT) -> {SHOW_FILE}, {EPISODES_FILE}")


def parse_show(channel, podcast):
    """Pull the show-level fields out of the feed's <channel> element."""
    image = channel.find(f"{ITUNES}image")
    image_url = image.get("href") if image is not None else None
    return {
        "title": text(channel, "title") or podcast["title"],
        "image": image_url or text(channel, "image/url"),
        "link": text(channel, "link"),
        "author": text(channel, f"{ITUNES}author") or text(channel, f"{ITUNES}owner/{ITUNES}name"),
        "description": strip_html(text(channel, "description") or text(channel, f"{ITUNES}summary")),
        "language": text(channel, "language"),
        "categories": [c.get("text") for c in channel.findall(f"{ITUNES}category") if c.get("text")],
    }


def parse_episodes(channel):
    """Return the feed's episodes, oldest first, skipping trailers and missing or duplicate guids."""
    dated = []  # (published, episode)
    seen_guids = set()
    for item in channel.findall("item"):
        title = text(item, "title") or "(untitled)"
        if text(item, f"{ITUNES}episodeType") == "trailer":
            print(f"  skipping trailer: {title}")
            continue
        guid = text(item, "guid")
        if guid is None:
            print(f"  WARNING: skipping episode with no guid: {title}")
            continue
        if guid in seen_guids:
            print(f"  WARNING: skipping episode with duplicate guid {guid!r}: {title}")
            continue
        seen_guids.add(guid)
        published = parse_date(text(item, "pubDate"))
        dated.append((published, parse_episode(item, guid, title, published)))
    # Sort by the full timestamp, not the stored date, so same-day episodes stay in order.
    # Episodes with no pubDate go last.
    dated.sort(key=lambda pair: (pair[0] is None, pair[0] or 0))
    return [episode for _, episode in dated]


def parse_episode(item, guid, title, published):
    """Pull one episode's fields out of an <item> element."""
    enclosure = item.find("enclosure")
    return {
        "guid": guid,
        "filename": guid_filename(guid),
        "title": title,
        "date": published.date().isoformat() if published else None,
        "description": strip_html(
            text(item, f"{CONTENT}encoded") or text(item, "description") or text(item, f"{ITUNES}summary")
        ),
        "audio_url": enclosure.get("url") if enclosure is not None else None,
        "audio_type": enclosure.get("type") if enclosure is not None else None,
        "duration_seconds": parse_duration(text(item, f"{ITUNES}duration")),
        "vtt_url": vtt_url(item),
    }


def guid_filename(guid):
    """The episode's filename: a 16-character hex hash of its guid (stable across runs)."""
    return hashlib.blake2b(guid.encode("utf-8"), digest_size=8).hexdigest()


def parse_date(value):
    """Parse an RFC 822 pubDate into an aware datetime in the feed's own zone, or None."""
    if value is None:
        return None
    try:
        published = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        print(f"  WARNING: unreadable pubDate {value!r}")
        return None
    # "-0000" means "zone unknown" and parses as naive; treat it as UTC.
    return published if published.tzinfo else published.replace(tzinfo=timezone.utc)


def parse_duration(value):
    """Convert an itunes:duration ("3600", "59:59" or "1:02:03") to whole seconds, or None."""
    if value is None:
        return None
    try:
        seconds = 0
        for part in value.split(":"):
            seconds = seconds * 60 + float(part)
    except ValueError:
        print(f"  WARNING: unreadable duration {value!r}")
        return None
    return round(seconds)


def vtt_url(item):
    """The URL of the episode's <podcast:transcript type="text/vtt">, or None."""
    for transcript in item.findall(f"{PODCAST}transcript"):
        if transcript.get("type") == "text/vtt" and transcript.get("url"):
            return transcript.get("url")
    return None


def text(element, path):
    """Return the stripped text at path under element, or None if missing or empty."""
    value = element.findtext(path)
    return value.strip() if value and value.strip() else None


class _TextExtractor(HTMLParser):
    """Collect the text of an HTML fragment, turning block tags into line breaks."""

    BLOCK_TAGS = {"p", "br", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def strip_html(value):
    """Convert an HTML (or plain) description to plain text: one paragraph per line."""
    if value is None:
        return None
    parser = _TextExtractor()
    parser.feed(value)
    parser.close()
    lines = (re.sub(r"\s+", " ", html.unescape(line)).strip() for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line) or None


def write_json(path, data):
    """Write data as pretty-printed UTF-8 JSON (non-ASCII kept as is), via a .part file."""
    part_path = path.with_name(path.name + ".part")
    with open(part_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(part_path, path)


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
