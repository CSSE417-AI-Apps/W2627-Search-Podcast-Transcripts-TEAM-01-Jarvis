"""Stage 1: download each podcast's RSS feed and save it as data/{folder_name}/feed.xml.

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
"""

import html
import json
import os
import re
import shutil
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"
FEED_FILENAME = "feed.xml"
USER_AGENT = "podcast-transcript-search/0.1"
TIMEOUT_SECONDS = 60

# Tags like <itunes:image> are stored by ElementTree as {full URL}image.
# Passing this dict to find() lets us write "itunes:image" instead.
NAMESPACES = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}


def main():
    """Run each step for every podcast in podcasts.json."""
    # fetch_feeds()  # uncomment to re-download every feed.xml
    parse_feeds()


def fetch_feeds():
    """Download every feed in podcasts.json and save the server's exact bytes as feed.xml."""
    for podcast in load_podcasts():
        feed_path = DATA_DIR / podcast["folder_name"] / FEED_FILENAME
        print(f"Fetching {podcast['title']} -> {feed_path}")
        try:
            size = download(podcast["feed_url"], feed_path)
        except Exception as e:
            print(f"  FAILED: {e}")
            continue
        print(f"  saved {size:,} bytes")


def parse_feeds():
    """Read each saved feed.xml (no network) and write show.json."""
    for podcast in load_podcasts():
        folder = DATA_DIR / podcast["folder_name"]
        feed_path = folder / FEED_FILENAME
        if not feed_path.exists():
            print(f"Skipping {podcast['title']}: no {feed_path}")
            continue
        channel = ET.parse(feed_path).getroot().find("channel")
        show = parse_show(channel)
        write_json(show, folder / "show.json")
        print(f"Parsed {show['title']} -> {folder / 'show.json'}")
        # next: parse_episodes(channel) -> episodes.json


def parse_show(channel):
    """Return the show's title, description, image and link from the <channel> element."""
    description = channel.findtext("description") or channel.findtext("itunes:summary", "", NAMESPACES)
    # Prefer <itunes:image>: Apple requires 1400-3000 px square art. RSS 2.0 <image> is spec'd at max 144 px wide.
    itunes_image = channel.find("itunes:image", NAMESPACES)
    image = (itunes_image.get("href") if itunes_image is not None else None) or channel.findtext("image/url")
    return {
        "title": (channel.findtext("title") or "").strip(),
        "description": html_to_text(description),
        "image": image,
        # Saved exactly as the feed gives it, even if dead. Checked 2026-12-08: jon-stewart's
        # link (art19.com/shows/jon-stewart) returns 404; the other four work.
        "link": (channel.findtext("link") or "").strip(),
    }


def html_to_text(text):
    """Strip HTML tags, keeping paragraph and line breaks as newlines."""
    text = re.sub(r"<br\s*/?>|</p>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def write_json(data, path):
    """Write data as pretty-printed UTF-8 JSON."""
    with open(path, "w", encoding="utf-8") as f:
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
