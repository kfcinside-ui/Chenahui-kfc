"""Add N random Spotify tracks to a playlist, skipping ones already there.

Env:
  SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, SPOTIFY_REFRESH_TOKEN  (required)
  SPOTIFY_PLAYLIST_ID   (required)
  TRACKS_PER_RUN        (default 30)
  HIPSTER_SHARE         (default 0.3)  share of rolls using the niche branch
  YEAR_FILTER_SHARE     (default 0.4)  share of rolls with a random year filter
"""

from __future__ import annotations

import argparse
import os
import random
import sys

from .sampler import Sampler
from .spotify import Spotify, refresh_access_token


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"Missing environment variable {name}")
    return value


def _float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


def run(api, playlist_id: str, count: int, sampler: Sampler, dry_run: bool = False) -> list:
    existing = api.playlist_item_ids(playlist_id)
    print(f"Playlist already has {len(existing)} tracks; collecting {count} new ones…")
    picks = sampler.collect(count, existing)
    for i, p in enumerate(picks, 1):
        print(f"{i:>3}. [{p.branch:7}] {p.artists} — {p.name}   (q={p.query!r}, offset={p.offset})")
    if len(picks) < count:
        print(f"Only found {len(picks)} of {count} (roll budget exhausted).")
    if picks and not dry_run:
        api.add_items(playlist_id, [p.uri for p in picks])
        print(f"Added {len(picks)} tracks.")
    elif dry_run:
        print("Dry run: nothing was added.")
    return picks


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=None, help="tracks to add (overrides TRACKS_PER_RUN)")
    parser.add_argument("--dry-run", action="store_true", help="only print the picks")
    parser.add_argument("--seed", type=int, default=None, help="random seed (for reproducing a run)")
    args = parser.parse_args(argv)

    count = args.count or int(os.environ.get("TRACKS_PER_RUN", "").strip() or 30)
    token = refresh_access_token(
        _env("SPOTIFY_CLIENT_ID"), _env("SPOTIFY_CLIENT_SECRET"), _env("SPOTIFY_REFRESH_TOKEN")
    )
    api = Spotify(token)
    sampler = Sampler(
        api,
        rng=random.Random(args.seed),
        hipster_share=_float_env("HIPSTER_SHARE", 0.3),
        year_share=_float_env("YEAR_FILTER_SHARE", 0.4),
    )
    run(api, _env("SPOTIFY_PLAYLIST_ID"), count, sampler, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
