"""Index official Store picture URLs by offer ID from a catalog feed."""
import argparse
from contextlib import ExitStack, closing
from pathlib import Path
import sqlite3
import tempfile
from urllib.parse import urlsplit
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile


def image_database(catalog):
    return catalog.with_suffix(".images.sqlite3")


def build_images(source, catalog):
    target = image_database(catalog.resolve())
    with closing(sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        metadata = dict(db.execute("SELECT key, value FROM metadata"))

    with tempfile.TemporaryDirectory(dir=target.parent) as tmp, ExitStack() as stack:
        if source.suffix.lower() == ".zip":
            archive = stack.enter_context(ZipFile(source))
            members = [name for name in archive.namelist() if name.lower().endswith(".xml")]
            if len(members) != 1:
                raise ValueError("Expected one XML feed in ZIP")
            feed = stack.enter_context(archive.open(members[0]))
        else:
            feed = stack.enter_context(source.open("rb"))
        events = iterparse(feed, events=("start", "end"))
        _, root = next(events)
        feed_date = root.get("date", "")
        if feed_date != metadata.get("feed_date"):
            raise ValueError("Image feed date differs from the catalog snapshot")

        output = Path(tmp) / target.name
        db = sqlite3.connect(output)
        stack.callback(db.close)
        db.executescript("""
            CREATE TABLE info (feed_date TEXT NOT NULL);
            CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT NOT NULL);
            CREATE TABLE images (offer_id TEXT PRIMARY KEY, url_id INTEGER NOT NULL REFERENCES urls(id)) WITHOUT ROWID;
        """)
        db.execute("INSERT INTO info VALUES (?)", (feed_date,))
        urls = {}
        rows = []
        offer_count = 0
        for event, element in events:
            if event == "start" and element.tag == "offers":
                offers = element
            if event != "end" or element.tag != "offer":
                continue
            offer_count += 1
            for picture in element.findall("picture"):
                url = (picture.text or "").strip()
                parsed = urlsplit(url)
                if parsed.scheme == "https" and parsed.netloc == "img.softline.com" and parsed.path:
                    image_id = urls.setdefault(url, len(urls) + 1)
                    rows.append((element.get("id"), image_id))
                    break
            offers.remove(element)
        if offer_count != int(metadata["offers"]):
            raise ValueError("Image feed offer count differs from the catalog snapshot")
        db.executemany("INSERT INTO urls VALUES (?, ?)", ((key, value) for value, key in urls.items()))
        db.executemany("INSERT INTO images VALUES (?, ?)", rows)
        db.commit()
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Image index integrity check failed")
        db.close()
        output.replace(target)
    return len(rows), len(urls), offer_count


if __name__ == "__main__":
    from .catalog import DATABASE

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--catalog", type=Path, default=DATABASE)
    args = parser.parse_args()
    covered, unique, total = build_images(args.source, args.catalog)
    print(f"{covered}/{total} offers, {unique} unique official pictures")
