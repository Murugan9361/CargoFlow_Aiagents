"""Shared pieces for the real-search tests. Nothing here, or in those tests, touches the network."""
import socket

import pytest

from app import cities
from app.adapters.web.extract import Claim
from app.adapters.web.fetch import Page, Site
from app.config import Settings, WebSettings


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to use the real network")

    real_connect = socket.socket.connect

    def connect(self, address):
        # asyncio's own wake-up socket pair connects to 127.0.0.1 on Windows; only that is let through.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return real_connect(self, address)
        return refuse()

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket.socket, "connect", connect)


FILLER = (
    "We handle export and import shipments by sea and air, documentation, packing and last mile delivery "
    "for manufacturers and traders, with a team that answers the same day and tracks every consignment."
)


def site(domain="kaverifreight.in", name="Kaveri Freight Forwarders", city="Chennai", body="", emails=(), phones=()) -> Site:
    pin = cities.pins()[cities.resolve(city)][0] + "001"
    text = f"{name}. We are a freight forwarding company based in {city}. {FILLER} {body}\nOffice: 12 Harbour Road, {city} {pin}\n"
    return Site(domain=domain, pages=(Page(f"https://{domain}/", text, tuple(emails), tuple(phones)),))


def claim(**changes) -> Claim:
    values = {
        "is_logistics_company": True,
        "company_name": "Kaveri Freight Forwarders",
        "business_type": "Forwarder",
        "business_type_quote": "We are a freight forwarding company",
        "address": None,
    }
    return Claim(**{**values, **changes})


def web_settings(**changes) -> Settings:
    web = WebSettings(**{"searxng_url": "http://searxng.test:8080", "extractor": "openrouter", "openrouter_api_key": "test-or", "openrouter_model": "test/model:free", **changes})
    return Settings(adapter_mode="web", redis_url=None, weekly_hour_ist=9, budgets={}, costs={}, web=web)
