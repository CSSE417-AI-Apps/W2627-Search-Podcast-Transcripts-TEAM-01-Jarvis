"""Stage 3: turn each episode's VTT or audio into one transcript file.

Writes data/{folder_name}/transcripts/{filename}.json:
    {"guid": ..., "title": ..., "source": "feed_vtt" | "whisper", "segments": [{start, end, text}, ...]}

Skips an episode that already has a transcript.
"""

import argparse
import html
import json
import os
import re
import signal
import sys
import time
from pathlib import Path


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
 