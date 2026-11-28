"""Refresh and publish complete catalog generations without changing the bundled snapshot."""
from contextlib import closing
from datetime import datetime
import fcntl
import gzip
import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
from uuid import uuid4
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .build_index import build as build_catalog
from .catalog import Catalog, DATABASE
from .images import build_images
from .semantic import INDEX, build as build_semantic

FEED_URL = "https://store.softline.ru/feeds/Mindbox.yml.gz"
SNAPSHOTS = DATABASE.parent / "snapshots"
GENERATION = re.compile(r"[a-f0-9]{64}-[a-f0-9]{12}")
LOGGER = logging.getLogger("uvicorn.error")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download_feed(destination):
    """Hash the decompressed XML so gzip header changes do not trigger rebuilds."""
    request = Request(FEED_URL, headers={"User-Agent": "SoftlineStoreAssistant/1.0"})
    deadline = monotonic() + 120
    digest = hashlib.sha256()
    total = 0
    with build_opener(NoRedirect()).open(request, timeout=20) as response:
        with gzip.GzipFile(fileobj=response) as feed, destination.open("wb") as output:
            while chunk := feed.read(256 * 1024):
                total += len(chunk)
                if total > 512 * 1024 * 1024 or monotonic() >= deadline:
                    raise ValueError("Softline feed exceeds download limits")
                digest.update(chunk)
                output.write(chunk)
    return digest.hexdigest()


class CatalogRefresh:
    def __init__(self, activate, *, root=SNAPSHOTS, interval=8 * 3600):
        self.root = root
        self.activate = activate
        self.interval = interval
        self.stop = Event()

    def active(self):
        try:
            value = (self.root / "current").read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            return None
        if GENERATION.fullmatch(value) and self.complete(self.root / value):
            return self.root / value
        return None

    @staticmethod
    def complete(path):
        return all((path / name).is_file() for name in
                   (DATABASE.name, INDEX.name, DATABASE.with_suffix(".images.sqlite3").name))

    def publish(self, snapshot):
        with NamedTemporaryFile(mode="w", encoding="ascii", dir=self.root, delete=False) as pointer:
            pointer.write(snapshot.name + "\n")
            temporary = Path(pointer.name)
        try:
            temporary.replace(self.root / "current")
        finally:
            temporary.unlink(missing_ok=True)

    def refresh_once(self):
        self.root.mkdir(exist_ok=True, parents=True)
        with (self.root / ".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            for abandoned in self.root.glob(".build-*"):
                if abandoned.is_dir() and not abandoned.is_symlink():
                    shutil.rmtree(abandoned)
            active = self.active()
            if active:
                try:
                    self.activate(active, None)
                except (OSError, ValueError, sqlite3.Error):
                    LOGGER.exception("Softline catalog refresh: active generation could not be reopened")
                    active = None
            with TemporaryDirectory(prefix=".build-", dir=self.root) as tmp:
                work = Path(tmp)
                source = work / "Mindbox.xml"
                digest = download_feed(source)
                if active and active.name.startswith(digest + "-"):
                    LOGGER.info("Softline catalog refresh: feed unchanged")
                    return
                database = work / DATABASE.name
                metadata = build_catalog(source, database)
                old_database = active / DATABASE.name if active else DATABASE
                old_index = active / INDEX.name if active else INDEX
                with closing(Catalog(old_database)) as current:
                    previous = current.metadata()
                date = datetime.fromisoformat(metadata["feed_date"])
                if (date < datetime.fromisoformat(previous["feed_date"])
                        or metadata["offers"] < int(previous["offers"]) // 2
                        or metadata.get("priced", 0) < int(previous.get("priced", 0)) // 2
                        or not metadata["categories"]):
                    raise ValueError("New Softline feed is older or contains an incomplete catalog")
                build_images(source, database)
                build_semantic(database, work / INDEX.name, reuse=(old_database, old_index))
                if self.stop.is_set():
                    return
                source.unlink()
                target = self.root / f"{digest}-{uuid4().hex[:12]}"
                work.rename(target)
                try:
                    self.activate(target, self.publish)
                except Exception:
                    shutil.rmtree(target)
                    raise
                LOGGER.info("Softline catalog refresh: published %s (%s offers)",
                            metadata["feed_date"], metadata["offers"])
            # Keep the previous generation and the bundled fallback. Only remove managed generations.
            for path in self.root.iterdir():
                if GENERATION.fullmatch(path.name) and path.is_dir() and path not in (active, target):
                    shutil.rmtree(path)

    def start(self):
        if self.interval > 0:
            Thread(name="softline-feed-refresh", target=self.run, daemon=True).start()

    def run(self):
        while not self.stop.is_set():
            try:
                self.refresh_once()
            except Exception:
                LOGGER.exception("Softline catalog refresh failed; keeping the last active snapshot")
                delay = min(self.interval, 1800)
            else:
                delay = self.interval
            self.stop.wait(delay)
