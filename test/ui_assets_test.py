"""Only the current chat shell and its assets remain publicly served."""

from html.parser import HTMLParser
from pathlib import Path
from struct import unpack_from

import pytest
from fastapi.testclient import TestClient

from main import app


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.links = {}
        self.icons = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "script" and fields.get("src"):
            self.urls.append(fields["src"])
        if tag == "link":
            if fields.get("rel") == "icon":
                self.icons.append(
                    (fields["href"].partition("?")[0], fields.get("type"))
                )
            elif fields.get("rel") == "stylesheet":
                self.urls.append(fields["href"])
            elif fields.get("rel") in ("manifest", "apple-touch-icon"):
                self.links[fields["rel"]] = fields["href"]


def test_current_entry_references_only_available_assets():
    ui = Path(__file__).resolve().parents[1] / "src" / "ui"
    with TestClient(app) as client:
        entry = client.get("/")
        assert entry.status_code == 200
        assert entry.content == (ui / "resume.html").read_bytes()
        assets = EntryAssets()
        assets.feed(entry.text)
        paths = [url.partition("?")[0] for url in assets.urls]
        assert set(paths) == {
            "/arrange.css",
            "/activity.css",
            "/media.css",
            "/history-view.js",
            "/reply-state.js",
            "/follow.js",
            "/media.js",
            "/activity.js",
        }
        assert 'id="activity-panel"' in entry.text
        assert paths.index("/follow.js") < paths.index("/activity.js")
        assert assets.icons == [("/favicon.svg", "image/svg+xml")]
        for url, path in zip(assets.urls, paths):
            response = client.get(url)
            assert response.status_code == 200
            assert response.content == (ui / path.lstrip("/")).read_bytes()


def test_installed_chat_opens_the_shell_and_serves_its_icons():
    with TestClient(app) as client:
        entry = client.get("/")
        assets = EntryAssets()
        assets.feed(entry.text)
        manifest = client.get(assets.links["manifest"]).json()
        assert manifest["display"] == "standalone"
        assert client.get(manifest["start_url"]).content == entry.content
        icons = {icon["sizes"]: icon["src"] for icon in manifest["icons"]}
        assert assets.links["apple-touch-icon"] in icons.values()
        for side in (192, 512):
            png = client.get(icons[f"{side}x{side}"]).content
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            assert unpack_from(">II", png, 16) == (side, side)


@pytest.mark.parametrize(
    "asset",
    [
        "arrange.js",
        "drawer.js",
        "resume.js",
        "toolbar.js",
        "steady.js",
        "chat.css",
        "drawer.css",
    ],
)
def test_retired_controller_assets_are_absent(asset):
    with TestClient(app) as client:
        assert client.get("/" + asset).status_code == 404
