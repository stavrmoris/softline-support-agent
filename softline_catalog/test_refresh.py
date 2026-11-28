"""Verify a failed refresh leaves the active catalog generation usable."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from softline_catalog.build_index import build
from softline_catalog.catalog import DATABASE
from softline_catalog.refresh import CatalogRefresh
from softline_catalog.semantic import INDEX

FEED = """<yml_catalog date="{date}"><shop><categories>
<category id="1">Software</category></categories><offers>
<offer id="p1" available="true"><name>Example</name><price>100</price><currencyId>RUR</currencyId>
<categoryId>1</categoryId><picture>https://img.softline.com/example.png</picture></offer>
</offers></shop></yml_catalog>"""


class CatalogRefreshTests(unittest.TestCase):
    def test_snapshot_switch_dedupe_and_failed_build(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / DATABASE.name
            xml = root / "fixture.xml"
            xml.write_text(FEED.format(date="2026-01-01 00:00"))
            build(xml, base)
            activated = []

            def activate(path, publish):
                if publish:
                    self.assertTrue(refresh.complete(path))
                    publish(path)
                    activated.append(path)

            date = "2026-01-02 00:00"

            def download(path):
                from hashlib import sha256
                payload = FEED.format(date=date).encode()
                path.write_bytes(payload)
                return sha256(payload).hexdigest()

            refresh = CatalogRefresh(activate, root=root / "snapshots")
            with patch("softline_catalog.refresh.DATABASE", base), \
                 patch("softline_catalog.refresh.download_feed", side_effect=download), \
                 patch("softline_catalog.refresh.build_semantic", side_effect=lambda _, path, **kwargs: path.touch()) as semantic:
                refresh.refresh_once()
                current = refresh.active()
                self.assertEqual(activated, [current])
                self.assertTrue((current / INDEX.name).exists())
                refresh.refresh_once()
                self.assertEqual(semantic.call_count, 1)
                date = "2026-01-03 00:00"
                semantic.side_effect = ValueError("broken index")
                with self.assertRaisesRegex(ValueError, "broken index"):
                    refresh.refresh_once()
                self.assertEqual(refresh.active(), current)
                self.assertEqual(activated, [current])
