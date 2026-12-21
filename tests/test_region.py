"""GMAPS_GL reaches every request that carries Google's gl= country parameter."""

from __future__ import annotations

from typing import Any

import pytest

from gmaps._places import PlacesAPI
from gmaps._search import SearchAPI

PLACE_ID = "ChIJwVp-8psHbUcRuN43n5iK72Y"


class RecordingTransport:
    def __init__(self) -> None:
        self.paths: list[str] = []

    async def get(self, path: str, **kwargs: Any) -> list[Any]:
        self.paths.append(path)
        return []


@pytest.mark.asyncio
@pytest.mark.parametrize(("value", "expected"), [(None, "us"), ("", "us"), ("GB", "gb")])
async def test_country_setting_reaches_every_request(monkeypatch, value, expected) -> None:
    if value is None:
        monkeypatch.delenv("GMAPS_GL", raising=False)
    else:
        monkeypatch.setenv("GMAPS_GL", value)
    transport = RecordingTransport()
    search = SearchAPI(transport)  # type: ignore[arg-type]

    await search.places("cafe", latitude=51.5, longitude=-0.12, max_results=1)
    await search.place_details(PLACE_ID, "0x1:0x2", "", "", "Cafe")
    await PlacesAPI(transport).get(PLACE_ID)  # type: ignore[arg-type]

    assert len(transport.paths) >= 3
    assert all(f"&gl={expected}&" in path for path in transport.paths)
