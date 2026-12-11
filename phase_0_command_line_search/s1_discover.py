"""Stage 1: download each podcast's RSS feed, then parse it into show.json and episodes.json.

For each podcast in data/podcasts.json, writes data/{folder_name}/feed.xml (the server's
exact bytes), show.json and episodes.json. A feed that is already saved is not downloaded
again unless you pass --force, so a plain run just re-parses the saved feeds.

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py           # parse saved feeds (download missing ones)
    python phase_0_command_line_search/s1_discover.py --force     # download every feed again for new episodes
"""

import argparse
import email.utils
import hashlib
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
NAMESPACES = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "podcast": "https://podcastindex.org/namespace/1.0",
}


def main():
    """Run each step for every podcast in podcasts.json."""
    parser = argparse.ArgumentParser(description="Download podcast RSS feeds and write show.json and episodes.json.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="download every feed again, even if feed.xml is already saved (to pick up new episodes)",
    )
    args = parser.parse_args()
    fetch_feeds(force=args.force)
    parse_feeds()


def fetch_feeds(force=False):
    """Download each feed in podcasts.json and save the server's exact bytes as feed.xml.

    A feed that is already saved is skipped unless force is True.
    """
    already_saved = 0
    for podcast in load_podcasts():
        feed_path = DATA_DIR / podcast["folder_name"] / FEED_FILENAME
        if feed_path.exists() and not force:
            already_saved += 1
            continue
        print(f"Fetching {podcast['title']} -> {feed_path}")
        try:
            size = download(podcast["feed_url"], feed_path)
        except Exception as e:
            print(f"  FAILED: {e}")
            continue
        print(f"  saved {size:,} bytes")
    if already_saved:
        print(f"{already_saved} feed(s) already saved, not downloaded (use --force for new episodes)")


def parse_feeds():
    """Read each saved feed.xml (no network) and write show.json and episodes.json."""
    for podcast in load_podcasts():
        folder = DATA_DIR / podcast["folder_name"]
        feed_path = folder / FEED_FILENAME
        if not feed_path.exists():
            print(f"Skipping {podcast['title']}: no {feed_path}")
            continue
        channel = ET.parse(feed_path).getroot().find("channel")
        show = parse_show(channel)
        write_json(show, folder / "show.json")
        episodes, trailers = parse_episodes(channel)
        write_json(episodes, folder / "episodes.json")
        with_vtt = sum(1 for e in episodes if e["vtt_url"])
        skipped = f", {trailers} trailer(s) skipped" if trailers else ""
        print(f"Parsed {show['title']}: {len(episodes)} episodes ({with_vtt} with VTT{skipped})")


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


def parse_episodes(channel):
    """Return (episodes, trailers): every episode in the <channel> as a dict, oldest first,
    and how many trailers were skipped.

    Also skips episodes with a missing or duplicate guid (with a warning).
    """
    episodes = []
    seen_guids = set()
    trailers = 0
    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()
        if (item.findtext("itunes:episodeType", "", NAMESPACES)).strip() == "trailer":
            trailers += 1
            continue
        guid = (item.findtext("guid") or "").strip()
        if not guid:
            print(f"  WARNING: skipping episode with no guid: {title}")
            continue
        if guid in seen_guids:
            print(f"  WARNING: skipping episode with duplicate guid {guid}: {title}")
            continue
        seen_guids.add(guid)

        published = email.utils.parsedate_to_datetime(item.findtext("pubDate"))
        enclosure = item.find("enclosure")
        if enclosure is None:
            print(f"  WARNING: no audio (<enclosure>) for: {title}")
        episodes.append({
            "guid": guid,
            "filename": hashlib.blake2b(guid.encode("utf-8"), digest_size=8).hexdigest(),
            "title": title,
            "date": published.date().isoformat(),
            "description": html_to_text(item.findtext("description") or ""),
            "audio_url": enclosure.get("url") if enclosure is not None else None,
            "audio_type": enclosure.get("type") if enclosure is not None else None,
            "duration_seconds": parse_duration(item.findtext("itunes:duration", None, NAMESPACES)),
            "vtt_url": find_vtt_url(item),
            "_published": published,  # full timestamp, only for sorting; removed below
        })
    episodes.sort(key=lambda e: e["_published"])
    for episode in episodes:
        del episode["_published"]
    return episodes, trailers


def find_vtt_url(item):
    """Return the url of the item's <podcast:transcript type="text/vtt">, or None."""
    for transcript in item.findall("podcast:transcript", NAMESPACES):
        if transcript.get("type") == "text/vtt":
            return transcript.get("url")
    return None


def parse_duration(text):
    """Convert an <itunes:duration> ("4536", "15:55" or "00:15:55") to whole seconds, or None."""
    if not text or not text.strip():
        return None
    seconds = 0
    for part in text.strip().split(":"):
        seconds = seconds * 60 + float(part)
    return int(seconds)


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
