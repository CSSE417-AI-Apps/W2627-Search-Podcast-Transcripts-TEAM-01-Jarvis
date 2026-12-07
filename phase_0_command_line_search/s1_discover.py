"""Stage 1: download each podcast's RSS feed and save it as data/{folder_name}/feed.xml.

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
"""

import json
import os
import shutil
import urllib.request
from pathlib import Path

DATA_DIR = Path("data")
PODCASTS_FILE = DATA_DIR / "podcasts.json"
USER_AGENT = "podcast-transcript-search/0.1"
TIMEOUT_SECONDS = 60


def main():
    """Run each step for every podcast in podcasts.json."""
    fetch_feeds()
    # parse_feeds()  # next: feed.xml -> show.json and episodes.json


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
