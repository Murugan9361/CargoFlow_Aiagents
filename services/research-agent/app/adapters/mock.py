"""Offline stand-ins for Apollo and Vibe Prospecting. Every company here is invented.

A run's data is derived from its run id, so a new run finds new companies and the
same run id always gives the same ones. The two adapters together return about 428
companies, spread over the last seven days, with every result status present.
"""
import random
from datetime import timedelta
from typing import ClassVar

from cargoflow_shared.db import utcnow

from app.adapters import Contact, Enrichment, RawCompany, ResearchAdapter
from app.config import ICP

CITY_SIZES = {"Chennai": 194, "Tuticorin": 64, "Mumbai": 106, "Nhava Sheva": 64}
TYPES = ["Forwarder"] * 42 + ["CHA"] * 28 + ["NVOCC"] * 16 + ["3PL"] * 8 + ["Courier"] * 6
SUFFIX = {
    "Forwarder": "Freight Forwarders",
    "CHA": "Clearing Agency",
    "NVOCC": "Container Lines",
    "3PL": "Logistics",
    "Courier": "Couriers",
}
TAMIL = ["முருகன்", "காவேரி", "வைகை", "பொதிகை", "தாமிரபரணி", "குமரன்", "செந்தில்", "அருணா"]
TAMIL_SUFFIX = {
    "Forwarder": "சரக்கு போக்குவரத்து",
    "CHA": "சுங்க முகவர்",
    "NVOCC": "கப்பல் சேவை",
    "3PL": "லாஜிஸ்டிக்ஸ்",
    "Courier": "கூரியர்",
}
ONSETS = ["b", "ch", "d", "g", "h", "j", "k", "l", "m", "n", "p", "r", "s", "t", "v", "y", "z"]
VOWELS = ["a", "e", "i", "o", "u", "aa", "ee"]
CONTACTS = ["Arun Kumar", "Divya Shankar", "செந்தில் முருகன்", "Sana Kapadia", "Rahul Mehta", "கவிதா ராஜன்"]
ROLES = ["Owner", "MD", "CEO", "CFO", "Operations Head"]
JOB_POSTS = [
    "Hiring an export documentation executive",
    "Operations staff wanted, strong Excel required",
    "Accounts executive with Tally experience",
]
NEWS = ["Opened a new branch this quarter", "Started a new trade lane to Jebel Ali"]

# Outcomes for companies that are not duplicates. Duplicates are made by repeating a company.
# email_only has a verified business email and no phone. no_phone has neither a phone nor a verified email.
OUTCOMES = [("enriched", 783), ("email_only", 55), ("no_phone", 75), ("no_decision_maker", 55), ("out_of_profile", 32)]
WITHOUT_PHONE = ("email_only", "no_phone")
DUPLICATE_SHARE = 0.133


def _outcome(external_id: str) -> str:
    rng = random.Random(f"outcome:{external_id}")
    return rng.choices([o for o, _ in OUTCOMES], weights=[w for _, w in OUTCOMES])[0]


def _type(external_id: str) -> str:
    return random.Random(f"type:{external_id}").choice(TYPES)


class MockAdapter(ResearchAdapter):
    is_mock: ClassVar[bool] = True
    share: ClassVar[float]

    def __init__(self, seed: int) -> None:
        self.seed = seed

    async def healthcheck(self) -> bool:
        return True

    async def search(self, icp: ICP, city: str) -> list[RawCompany]:
        total = round(CITY_SIZES.get(city, 0) * self.share)
        unique = total - round(total * DUPLICATE_SHARE)
        rng = random.Random(f"{self.name}:{self.seed}:{city}")
        now = utcnow()
        found: list[RawCompany] = []
        for i in range(unique):
            external_id = f"{self.name}-{self.seed}-{city}-{i}"
            kind = _type(external_id)
            token = "".join(rng.choice(ONSETS) + rng.choice(VOWELS) for _ in range(4))
            if city in ("Chennai", "Tuticorin") and i % 9 == 0:
                name = f"{rng.choice(TAMIL)} {token} {TAMIL_SUFFIX[kind]}"
            else:
                name = f"{token.title()} {SUFFIX[kind]}"
            phone = None if _outcome(external_id) in WITHOUT_PHONE else f"+91{rng.randrange(6 * 10**9, 10**10)}"
            found.append(
                RawCompany(
                    external_id=external_id,
                    name=name,
                    city=city,
                    domain=f"{token}-{self.seed}.example",
                    gst_number=f"33MOCK{rng.randrange(10**8, 10**9)}",
                    phone=phone,
                    found_at=now - timedelta(days=rng.randrange(7)),
                )
            )
        originals = list(found)
        for n in range(total - unique):
            original = rng.choice(originals)
            found.append(
                RawCompany(
                    external_id=f"{original.external_id}-again-{n}",
                    name=original.name,
                    city=city,
                    domain=original.domain,
                    found_at=original.found_at,
                )
            )
        return found

    async def enrich(self, company: RawCompany) -> Enrichment:
        rng = random.Random(f"enrich:{company.external_id}")
        out = _outcome(company.external_id) == "out_of_profile"
        return Enrichment(
            city=company.city,
            branches=rng.randint(1, 6),
            staff_size=rng.randint(400, 900) if out else rng.randint(12, 140),
            business_type=_type(company.external_id),
            website=f"https://{company.domain}" if company.domain else None,
            job_posts=rng.sample(JOB_POSTS, k=rng.randint(0, 2)),
            news=rng.sample(NEWS, k=rng.randint(0, 1)),
        )

    async def find_contacts(self, company: RawCompany) -> list[Contact]:
        outcome = _outcome(company.external_id)
        if outcome == "no_decision_maker":
            return []
        rng = random.Random(f"contact:{company.external_id}")
        has_phone = outcome not in WITHOUT_PHONE
        return [
            Contact(
                name=rng.choice(CONTACTS),
                role=rng.choice(ROLES),
                phone=f"+91{rng.randrange(6 * 10**9, 10**10)}" if has_phone else None,
                email=f"contact@{company.domain}" if company.domain else None,
                phone_verified=has_phone,
                email_verified=bool(company.domain) and outcome != "no_phone",
            )
        ]


class MockApolloAdapter(MockAdapter):
    name: ClassVar[str] = "apollo"
    share: ClassVar[float] = 0.6


class MockVibeProspectingAdapter(MockAdapter):
    name: ClassVar[str] = "vibe"
    share: ClassVar[float] = 0.4
