from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class BrandConfig:
    slug: str
    name: str
    c24_slug: str
    c24_manufacturer_id: int | None
    models: list[str]
    seed_pages: list[str] = field(default_factory=list)
    search_model_ids: list[int] = field(default_factory=list)


@dataclass
class Config:
    root: Path
    db_url: str
    cache_dir: Path
    browser_profile: Path
    log_dir: Path
    fetch: dict
    sampling: dict
    discovery: dict
    brands: list[BrandConfig]

    def brand(self, slug: str) -> BrandConfig:
        for b in self.brands:
            if b.slug == slug:
                return b
        raise KeyError(f"brand {slug!r} not in config")


def find_config(start: Path | None = None) -> Path:
    env = os.environ.get("WATCHSIZE_CONFIG")
    if env:
        return Path(env)
    p = (start or Path.cwd()).resolve()
    for d in [p, *p.parents]:
        if (d / "watchsize.toml").exists():
            return d / "watchsize.toml"
    raise FileNotFoundError("watchsize.toml not found (run from the project folder or set WATCHSIZE_CONFIG)")


def load_config(path: Path | None = None) -> Config:
    path = path or find_config()
    raw = tomllib.loads(path.read_text())
    root = path.parent
    paths = raw.get("paths", {})
    return Config(
        root=root,
        db_url=os.environ.get("WATCHSIZE_DB") or raw["database"]["url"],
        cache_dir=root / paths.get("cache_dir", "data/raw"),
        browser_profile=root / paths.get("browser_profile", "data/browser-profile"),
        log_dir=root / paths.get("log_dir", "logs"),
        fetch=raw.get("fetch", {}),
        sampling=raw.get("sampling", {}),
        discovery=raw.get("discovery", {}),
        brands=[BrandConfig(**b) for b in raw.get("brand", [])],
    )
