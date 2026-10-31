from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ImportError:  # Python 3.9 / 3.10
    import tomli as tomllib


@dataclass
class BrandConfig:
    slug: str                                   # must match a module in watchsize.sources
    name: str
    enabled: bool = True
    variants_per_reference: int = 1             # product pages fetched per case-level reference; 0 = all
    refresh_after_days: int = 0                 # re-fetch pages older than this (price changes); 0 = never
    mens_min_diameter_mm: float = 36.0          # used when the brand doesn't publish gender
    mens_min_length_mm: float = 33.0            # same, for rectangular cases (no diameter)
    # Collections classified as not men's whatever their size (Lady-Datejust, Cartier jewellery
    # watches). They are still fetched; this only affects is_mens.
    womens_families: list[str] = field(default_factory=list)
    # Watch types by collection, e.g. {"dive": ["submariner", "sea-dweller"]} (see watchsize/types.py),
    # and collections that don't get a type the other rules would give them.
    type_families: dict[str, list[str]] = field(default_factory=dict)
    not_type_families: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Config:
    root: Path
    db_url: str
    cache_dir: Path
    log_dir: Path
    fetch: dict
    brands: list[BrandConfig]
    images_dir: Path = Path("data/images")
    thumbs_dir: Path = Path("data/thumbs")          # small copies of the front shots, for the gallery
    images: dict = field(default_factory=dict)      # [images]: pacing and cap for `watchsize images`

    def brand(self, slug: str) -> BrandConfig:
        for b in self.brands:
            if b.slug == slug:
                return b
        raise SystemExit(f"brand {slug!r} not in watchsize.toml (have: {', '.join(b.slug for b in self.brands)})")

    def enabled_brands(self) -> list[BrandConfig]:
        return [b for b in self.brands if b.enabled]


def find_config(start: Path | None = None) -> Path:
    env = os.environ.get("WATCHSIZE_CONFIG")
    if env:
        return Path(env)
    p = (start or Path.cwd()).resolve()
    for d in [p, *p.parents]:
        if (d / "watchsize.toml").exists():
            return d / "watchsize.toml"
    raise FileNotFoundError("watchsize.toml not found (run from the project folder or set WATCHSIZE_CONFIG)")


def _brand_args(b: dict) -> dict:
    b = dict(b)
    if "skip_families" in b:                    # older name, from when these weren't fetched at all
        b["womens_families"] = list(b.pop("skip_families")) + list(b.get("womens_families", []))
    return b


def load_config(path: Path | None = None) -> Config:
    path = path or find_config()
    raw = tomllib.loads(path.read_text())
    root = path.parent
    paths = raw.get("paths", {})
    return Config(
        root=root,
        db_url=os.environ.get("WATCHSIZE_DB") or raw["database"]["url"],
        cache_dir=root / paths.get("cache_dir", "data/raw"),
        log_dir=root / paths.get("log_dir", "logs"),
        fetch=raw.get("fetch", {}),
        # [brand_defaults] applies to every [[brand]] block; a brand's own setting wins
        brands=[BrandConfig(**_brand_args({**raw.get("brand_defaults", {}), **b})) for b in raw.get("brand", [])],
        images_dir=root / paths.get("images_dir", "data/images"),
        thumbs_dir=root / paths.get("thumbs_dir", "data/thumbs"),
        images=raw.get("images", {}),
    )
