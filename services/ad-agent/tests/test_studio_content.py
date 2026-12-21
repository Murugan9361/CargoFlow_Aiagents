"""Catalog, icons, wording, safety and posters."""
import json
import xml.etree.ElementTree as ET

import pytest

from app.studio import creative, data, poster, safety, wording

SPEC_DOMAINS = 21
READY = [(d, p) for d, v in data.domains().items() for p in v["products"]]


def test_domains_come_from_the_catalog_and_empty_ones_are_to_be_added() -> None:
    domains = data.domains()
    assert len(domains) >= SPEC_DOMAINS
    assert all((d["status"] == "to be added") == (not d["products"]) for d in domains.values())
    assert {d for d, v in domains.items() if v["risk"] == "regulated"} == {
        "banking_finance", "insurance", "healthcare", "legal_compliance", "government_public",
        "pharmacy_retail", "jewellery_retail", "aviation_services", "nonprofit_donations"}


def test_every_icon_has_a_domain_and_an_animation_and_renders() -> None:
    css = (data.ICONS / "icons.css").read_text(encoding="utf-8")
    for icon in data.icons():
        assert icon["domain"] and icon["animation"], icon
        assert f".ic-{icon['animation']}" in css
        assert ET.parse(data.ICONS / icon["file"]).getroot().tag.endswith("svg")
    assert {i["domain"] for i in data.icons()} >= set(data.domains())
    motions = [i["animation"] for i in data.icons() if i["poster_type"]]
    assert len(motions) == len(set(motions)) == len(data.poster_types())


@pytest.mark.parametrize("poster_type", data.poster_types())
@pytest.mark.parametrize("size", data.platforms()["sizes"])
def test_every_poster_type_renders_at_every_size(poster_type: str, size: str) -> None:
    b = wording.brief("electronics", "Laptops", poster_type, None, "facebook", "practical", "normal")
    best = wording.choose(wording.template_concepts(b), b)["best"]
    for language in data.LANGUAGES:
        for animated in (True, False):
            svg = poster.render(domain="electronics", poster_type=poster_type, product="Laptops",
                                copy=best[language], language=language, size=size, animated=animated)
            root = ET.fromstring(svg)
            assert [int(root.get("width")), int(root.get("height"))] == data.platforms()["sizes"][size]
            assert ("@keyframes" in svg) == animated
    assert "prefers-reduced-motion" in poster.render(domain="electronics", poster_type=poster_type, product="Laptops",
                                                     copy=best["english"], language="english", size=size)


def test_every_product_in_every_domain_gets_safe_copy_within_limits() -> None:
    assert READY
    for domain, product in READY:
        for length in ("normal", "shorter"):
            b = wording.brief(domain, product, "product", None, "facebook", "practical", length)
            result = wording.choose(wording.template_concepts(b), b)
            assert len(result["alternates"]) == 2 and not result["dropped"], (domain, product, result["dropped"])
            for language in data.LANGUAGES:
                assert not safety.length_problems(result["best"][language]), (domain, product, language, result["best"][language])


def test_concepts_failing_claim_safety_are_dropped() -> None:
    b = wording.brief("healthcare", "Medical devices and pharma inputs"
                      if "Medical devices and pharma inputs" in data.domains()["healthcare"]["products"]
                      else data.domains()["healthcare"]["products"][0], "product", None, "x", "urgent", "normal")
    good = wording.template_concepts(b)
    bad = good[2].model_copy(deep=True)
    bad.english.primary_text = "Guaranteed cure in 2 days"
    result = wording.choose([good[0], good[1], bad], b)
    assert result["dropped"] == ["urgent"] and result["best"]["name"] != "urgent"
    with pytest.raises(wording.UnsafeCopy):
        wording.choose([bad, bad, bad], b)


@pytest.mark.parametrize("text", ["Only ₹500", "50% off today", "We guarantee delivery", "Best in India",
                                  "गारंटी के साथ", "தள்ளுபடி", "Assured returns", "Hurry, limited offer"])
def test_unapproved_claims_are_caught(text: str) -> None:
    assert safety.violations(text, [], "Laptops")


def test_platform_limits() -> None:
    assert safety.platform_problems("x", "product", "a" * 281)
    assert not safety.platform_problems("x", "product", "a" * 280)
    assert safety.platform_problems("youtube", "product", "hello")
    assert not safety.platform_problems("youtube", "video_teaser", "hello")


@pytest.mark.parametrize("size", data.platforms()["sizes"])
def test_text_button_and_brand_do_not_overlap(size: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(creative, "photo", lambda *_: None)  # the drawn layout; the photo one is below
    long = {"headline": "Aluminium sheets, made to matter", "cta": "Send a Message",
            "primary_text": "Do not leave Aluminium sheets for later. Message CargoFlow today and plan your next step with us."}
    for language in data.LANGUAGES:
        svg = poster.render(domain="electronics", poster_type="product", product="Laptops",
                            copy=long, language=language, size=size, animated=False, brand="Acme Traders")
        root = ET.fromstring(svg)
        ns = "{http://www.w3.org/2000/svg}"
        button = [r for r in root.iter(f"{ns}rect")][-1]
        top, bottom = int(button.get("y")), int(button.get("y")) + int(button.get("height"))
        texts = list(root.iter(f"{ns}text"))
        body, brand = texts[-3], texts[-1]
        assert max(float(t.get("y")) for t in body) + 0.3 * int(body.get("font-size")) <= top, language
        assert float(brand[0].get("y")) - 0.8 * int(brand.get("font-size")) >= bottom, language


def test_every_library_ad_is_safe_within_limits_and_offered() -> None:
    for domain, entries in data.library().items():
        for product, entry in entries.items():
            offered = [p.lower() for p in data.domains()[domain]["products"]]
            assert product.lower() in offered, (domain, product)
            for copy in entry.values():
                assert not safety.violations(" ".join(copy.values()), [], product), (product, copy)
                assert not safety.length_problems(copy), (product, copy)


def test_a_product_with_a_photo_gets_the_photo_poster() -> None:
    copy = creative.lookup("customer_support", "Knowledge base")["english"]
    for size in data.platforms()["sizes"]:
        svg = poster.render(domain="customer_support", poster_type="product", product="Knowledge base",
                            copy=copy, language="english", size=size)
        ET.fromstring(svg)
        assert "data:image/jpeg;base64," in svg and "WhatsApp us" in svg


def test_every_domain_has_a_photo_for_its_products() -> None:
    for domain in data.domains():
        assert creative.photo(domain, "no photo of its own"), domain


@pytest.mark.parametrize("size", data.platforms()["sizes"])
def test_photo_poster_fits_and_shows_only_the_client_company(size: str) -> None:
    copy = creative.lookup("customer_support", "Knowledge base")["english"]
    ns = "{http://www.w3.org/2000/svg}"
    kw = dict(domain="customer_support", poster_type="product", product="Knowledge base",
              copy=copy, language="english", size=size, animated=False)
    plain = poster.render(**kw)
    assert "CargoFlow" not in plain and "Acme" not in plain
    root = ET.fromstring(poster.render(**kw, brand="Acme & Sons"))
    texts = list(root.iter(f"{ns}text"))
    assert texts[0].text == "ACME & SONS"
    button = [r for r in root.iter(f"{ns}rect")][-1]
    ys = [float(t.get("y")) for t in texts[:-1]]
    assert ys == sorted(ys) and ys[-1] < int(button.get("y")), "lines run downwards and stop above the button"
    assert int(button.get("y")) + int(button.get("height")) < int(root.get("height"))


def test_every_domain_has_a_safe_whole_domain_ad() -> None:
    assert set(data.domain_ads()) == set(data.domains())
    for domain, info in data.domains().items():
        copy = creative.lookup(domain, info["names"]["english"])["english"]
        assert not safety.violations(" ".join(copy.values()), [], domain), domain
        assert not safety.length_problems(copy), domain
        assert "CargoFlow" not in " ".join(copy.values())


def test_no_written_ad_names_our_own_company_and_every_product_has_one() -> None:
    assert "CargoFlow" not in json.dumps(data.library(), ensure_ascii=False)
    for domain, info in data.domains().items():
        for product in info["products"]:
            assert creative.lookup(domain, product), (domain, product)

