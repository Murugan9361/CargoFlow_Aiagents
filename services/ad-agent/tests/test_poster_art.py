"""Posters with no picture of their own get a loud, unique, repeatable backdrop (not the domain's stock photo)."""
import re
import xml.etree.ElementTree as ET

import pytest

from app.studio import creative, data, poster

COPY = {"headline": "Make waves. Move barrels.", "primary_text": "Sorted early, moved well. Talk to us.", "cta": "WhatsApp us"}


def draw(product, domain="energy_utilities", language="english", size="square", picture=None):
    return poster.render(domain=domain, poster_type="product", product=product, copy=COPY, language=language,
                         size=size, animated=False, brand="CargoFlow", picture=picture)


def test_the_backdrop_is_the_same_every_time_and_differs_per_product():
    assert draw("Crude oil") == draw("Crude oil")
    assert draw("Crude oil") != draw("Diesel")


def test_many_products_get_many_different_looks():
    looks = {re.search(r'<rect width="\d+" height="\d+" fill="(#\w+)"/><g', draw(p, domain="food_beverage")).group(1) for p in
             (f"Product {i}" for i in range(40))}
    assert len(looks) >= 5


def test_the_domain_stock_photo_is_not_used_for_a_product_without_its_own_picture(monkeypatch):
    monkeypatch.setattr(creative, "has_own_photo", lambda product: False)
    assert "<image" not in draw("Crude oil")


def test_a_picture_made_for_the_product_is_still_shown(monkeypatch):
    monkeypatch.setattr(creative, "photo", lambda *_: "data:image/jpeg;base64,AAAA")
    assert "<image" in draw("Crude oil", picture="made.jpg")


@pytest.mark.parametrize("size", data.platforms()["sizes"])
@pytest.mark.parametrize("language", data.LANGUAGES)
def test_the_art_poster_is_valid_svg_in_every_size_and_language(monkeypatch, size, language):
    monkeypatch.setattr(creative, "has_own_photo", lambda product: False)
    root = ET.fromstring(draw("Crude oil", language=language, size=size))
    w, h = data.platforms()["sizes"][size]
    assert root.get("width") == str(w) and root.get("height") == str(h)
    texts = [t for t in root.iter("{http://www.w3.org/2000/svg}text")]
    assert len(texts) >= 4
