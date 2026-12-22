"""A run should not wait on dead servers or open websites one at a time."""

import asyncio
import time

import httpx
import pytest
from cargoflow_shared.adapters import AdapterError

from app.adapters.web.osm import OpenStreetMap


def servers(calls: list[str], good: str, slow: float = 0.0):
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == good:
            return httpx.Response(200, json={"elements": []})
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<html>busy</html>")

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def osm(client) -> OpenStreetMap:
    return OpenStreetMap("https://n.example", "https://a.example/i,https://b.example/i,https://c.example/i", client=client)


async def test_overpass_servers_are_asked_together_and_the_first_good_answer_wins() -> None:
    calls: list[str] = []
    places = osm(servers(calls, "c.example"))
    data = await places._fetch("overpass", {"data": "x"}, lambda _: None)
    assert data == {"elements": []} and sorted(calls) == ["a.example", "b.example", "c.example"]


async def test_a_server_that_just_failed_is_left_alone_for_a_while() -> None:
    calls: list[str] = []
    places = osm(servers(calls, "c.example"))
    await places._fetch("overpass", {"data": "x"}, lambda _: None)
    calls.clear()
    await places._fetch("overpass", {"data": "y"}, lambda _: None)
    assert calls == ["c.example"]


async def test_when_every_server_fails_the_reason_is_reported_without_waiting_for_each_in_turn() -> None:
    calls: list[str] = []
    places = osm(servers(calls, "nobody"))
    started = time.monotonic()
    with pytest.raises(AdapterError, match="unreadable answer"):
        await places._fetch("overpass", {"data": "z"}, lambda _: None)
    assert time.monotonic() - started < 2 and len(calls) == 3
