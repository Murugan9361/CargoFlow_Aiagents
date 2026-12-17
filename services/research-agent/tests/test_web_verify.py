"""Only what is really written on the company's own website may be saved."""
import pytest
from web_helpers import claim, no_network, site  # noqa: F401

from app import cities
from app.services import verify


def fields(s, c=None, city="Chennai"):
    return verify.check(s, c or claim(), city).evidence(city)["fields"]


# --- invented or wrong companies ---


@pytest.mark.parametrize("name", ["Global Oceanic Cargo Solutions", "Kaveri Freight Forwarders Mumbai Branch", "Vaigai Shipping", "", None])
def test_a_company_name_that_is_not_on_the_website_is_rejected(name) -> None:
    assert verify.check(site(), claim(company_name=name), "Chennai") is None


@pytest.mark.parametrize("name", ["Logistics", "Freight Services", "International Cargo Pvt Ltd", "Shipping Company"])
def test_a_generic_name_identifies_nobody_and_is_rejected(name) -> None:
    assert verify.check(site(body=name), claim(company_name=name), "Chennai") is None


def test_a_name_is_matched_on_whole_words() -> None:
    assert verify.check(site(name="Kaverix Freightways"), claim(company_name="Kaveri Freight"), "Chennai") is None


def test_a_legal_suffix_the_site_leaves_out_does_not_matter() -> None:
    assert verify.check(site(), claim(company_name="Kaveri Freight Forwarders Pvt Ltd"), "Chennai") is not None


def test_a_tamil_company_name_is_matched() -> None:
    name = "முருகன் சரக்கு போக்குவரத்து"
    assert verify.check(site(name=name), claim(company_name=name), "Chennai").name == name


def test_a_site_the_model_says_is_not_a_logistics_company_is_rejected() -> None:
    assert verify.check(site(), claim(is_logistics_company=False), "Chennai") is None


# --- websites rejected before any AI money is spent ---


@pytest.mark.parametrize("phrase", ["This domain is for sale", "Buy this domain today", "Website coming soon", "Account suspended"])
def test_parked_and_placeholder_websites_are_rejected(phrase) -> None:
    assert verify.precheck(site(body=phrase)) == "parked or placeholder website"


def test_an_almost_empty_website_is_rejected() -> None:
    from app.adapters.web.fetch import Page, Site

    assert verify.precheck(Site("x.in", (Page("https://x.in/", "Freight"),))) == "too little content"


def test_a_website_with_nothing_about_logistics_is_rejected() -> None:
    from app.adapters.web.fetch import Page, Site

    text = "We bake sourdough bread and birthday cakes every morning. " * 10
    assert verify.precheck(Site("bakery.in", (Page("https://bakery.in/", text),))) == "nothing about logistics on the website"


def test_a_normal_company_website_passes_the_precheck() -> None:
    assert verify.precheck(site()) is None


@pytest.mark.parametrize(
    "domain",
    ["indiamart.com", "dir.indiamart.com", "justdial.com", "linkedin.com", "in.linkedin.com", "facebook.com",
     "zaubacorp.com", "apollo.io", "cbic.gov.in", "chennaiport.gov.in", "iitm.ac.in", "localhost", None],
)
def test_directories_social_and_government_sites_are_not_company_websites(domain) -> None:
    assert not verify.is_company_domain(domain)


@pytest.mark.parametrize("domain", ["kaverifreight.in", "vaigaishipping.co.in", "notindiamart.com"])
def test_ordinary_domains_are_company_websites(domain) -> None:
    assert verify.is_company_domain(domain)


# --- location ---


def test_location_is_verified_when_the_city_is_on_the_site() -> None:
    f = fields(site())["location"]
    assert f == {"status": "verified", "value": "Chennai", "source_url": "https://kaverifreight.in/"}


@pytest.mark.parametrize("city,written", [("Chennai", "Madras"), ("Tuticorin", "Thoothukudi"), ("Bengaluru", "Bangalore"),
                                          ("Kochi", "Cochin"), ("Nhava Sheva", "Navi Mumbai"), ("Gurugram", "Gurgaon")])
def test_other_names_for_a_city_are_recognised(city, written) -> None:
    assert fields(site(city=written), city=city)["location"]["value"] == written


def test_location_is_not_assumed_from_the_search_query() -> None:
    company = verify.check(site(city="Jaipur", emails=["info@kaverifreight.in"]), claim(), "Chennai")
    assert company.evidence("Chennai")["fields"]["location"]["status"] == "not_found"
    assert company.status() == "Needs review"


def test_the_city_list_covers_major_indian_cities() -> None:
    wanted = ["Delhi", "Mumbai", "Bengaluru", "Hyderabad", "Chennai", "Kolkata", "Pune", "Ahmedabad", "Kochi",
              "Visakhapatnam", "Coimbatore", "Surat", "Jaipur", "Ludhiana", "Guwahati", "Indore", "Tuticorin", "Mundra"]
    assert set(wanted) <= set(cities.load())
    assert len(cities.load()) >= 50


def test_city_names_resolve_to_one_spelling() -> None:
    assert cities.resolve(" bangalore ") == "Bengaluru"
    assert cities.resolve("MADRAS") == "Chennai"
    assert cities.resolve("Atlantis") is None


# --- business type ---


def test_business_type_is_verified_when_the_quote_is_on_the_site() -> None:
    f = fields(site())["business_type"]
    assert (f["status"], f["value"], f["quote"]) == ("verified", "Forwarder", "We are a freight forwarding company")


def test_business_type_is_unverified_when_the_quote_is_invented() -> None:
    f = fields(site(), claim(business_type="NVOCC", business_type_quote="We are a licensed NVOCC operator"))["business_type"]
    assert f["status"] == "unverified"


def test_business_type_is_unverified_when_a_real_quote_does_not_support_it() -> None:
    f = fields(site(), claim(business_type="NVOCC", business_type_quote="We are a freight forwarding company"))["business_type"]
    assert f["status"] == "unverified"


# --- address ---


def test_an_address_on_the_site_is_kept() -> None:
    s = site(body="Office: 14 Harbour Road, George Town")
    assert fields(s, claim(address="14 Harbour Road, George Town"))["address"]["status"] == "verified"


def test_an_invented_address_is_discarded_entirely() -> None:
    f = fields(site(), claim(address="221 Marina Towers, Anna Salai"))["address"]
    assert f == {"status": "not_found", "value": None, "source_url": None}


# --- contact details: read from the page by code, never taken from the model ---


def test_the_model_has_no_way_to_supply_an_email_or_phone() -> None:
    sneaky = claim().model_validate({**claim().model_dump(), "email": "fake@kaverifreight.in", "phone": "+919840012345"})
    f = fields(site(), sneaky)
    assert f["email"]["status"] == f["phone"]["status"] == "not_found"


def test_a_business_email_on_the_company_domain_is_found() -> None:
    f = fields(site(body="Write to info@kaverifreight.in"))["email"]
    assert f == {"status": "verified", "value": "info@kaverifreight.in", "source_url": "https://kaverifreight.in/"}


def test_a_role_mailbox_is_preferred_over_a_persons_address() -> None:
    assert fields(site(body="ravi@kaverifreight.in info@kaverifreight.in"))["email"]["value"] == "info@kaverifreight.in"


@pytest.mark.parametrize("address", ["kaverifreight@gmail.com", "info@some-web-designer.com", "info@kaverifreight.in.evil.com"])
def test_personal_and_other_peoples_email_addresses_are_not_saved(address) -> None:
    assert fields(site(emails=[address]))["email"]["status"] == "not_found"


@pytest.mark.parametrize("written", ["+91 44 2345 6789", "044-2345 6789", "+91-98400-12345", "0091 98400 12345"])
def test_published_phone_numbers_are_found(written) -> None:
    value = fields(site(body=f"Call {written}", phones=[written] if written.startswith("0091") else []))["phone"]["value"]
    assert value in ("+914423456789", "+919840012345")


@pytest.mark.parametrize("text", ["PIN 600001", "GSTIN 33ABCDE1234F1Z5", "Established 1998, 250000 shipments", "IEC 0512345"])
def test_other_numbers_are_not_mistaken_for_phone_numbers(text) -> None:
    assert fields(site(body=text))["phone"]["status"] == "not_found"


def test_a_company_with_no_contact_details_needs_review() -> None:
    assert verify.check(site(), claim(), "Chennai").status() == "Needs review"


def test_a_company_with_city_and_a_published_contact_is_enriched() -> None:
    assert verify.check(site(emails=["info@kaverifreight.in"]), claim(), "Chennai").status() == "Enriched"
