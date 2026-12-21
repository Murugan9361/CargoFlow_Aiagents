"""50 made-up leads for trying the agent locally: 20 from ads, 20 from outreach, 10 test leads.

  docker compose -f infra/docker-compose.yml exec whatsapp-agent python -m app.sample_data
  docker compose -f infra/docker-compose.yml exec whatsapp-agent python -m app.sample_data --clear

Every name, number, company detail and budget here is invented. Running it again replaces the samples.
The chats follow the fixed script even when an AI key is saved, so loading them costs nothing.
Their events are stored as already published, so the Calling and Handoff agents never receive them.
"""
import asyncio
import sys

from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import make_engine, utcnow

from app import models as m
from app.adapters import MockProvider
from app.kit import kit
from app.services import conversations, intake

# How each chat goes. {r} requirement, {w} route, {t} timeline.
ENGLISH = {
    "call": ["{r}", "{w}", "{t}", "Yes, call me"],
    "no_call": ["{r}", "{w}", "{t}", "No, not now"],
    "partway": ["{r}", "{w}"],
    "price": ["{r}", "What is the price?"],
    "person": ["{r}", "I want to talk to a person"],
    "stop": ["STOP"],
    "silent": [],
}
TAMIL = {
    **ENGLISH,
    "call": ["{r}", "{w}", "{t}", "ஆம்"],
    "no_call": ["{r}", "{w}", "{t}", "வேண்டாம்"],
    "price": ["{r}", "விலை என்ன?"],
    "person": ["{r}", "ஒருவரிடம் பேச வேண்டும்"],
}
INTEREST = {"call": "high", "price": "high", "person": "medium", "partway": "medium",
            "no_call": "low", "stop": "low", "silent": "unknown"}

# (name, outcome, requirement, route, timeline, budget, service)
AD = [
    ("Senthil Murugan", "call", "Garments", "Tiruppur to Dubai", "This month", "3 lakh", "Sea freight"),
    ("Arun Kumar", "call", "Spices", "Kochi to Singapore", "Next week", "1.5 lakh", "Air freight"),
    ("Priya Sundaram", "partway", "Auto parts", "Chennai to Colombo", "", "", "Sea freight"),
    ("Imran Mohamed", "no_call", "Machinery", "Coimbatore to Muscat", "After March", "8 lakh", "Sea freight"),
    ("Deepa Raman", "stop", "", "", "", "", ""),
    ("Karthik Raja", "price", "Textiles", "", "", "2 lakh", "Sea freight"),
    ("Meena Perumal", "person", "Leather goods", "", "", "4 lakh", "Customs clearance"),
    ("Rahul Verma", "silent", "", "", "", "", ""),
    ("Anitha Joseph", "call", "Frozen seafood", "Tuticorin to Malaysia", "In two weeks", "6 lakh", "Reefer container"),
    ("Vignesh Babu", "no_call", "Furniture", "Chennai to Doha", "Next quarter", "2 lakh", "Sea freight"),
    ("முருகேசன்", "call", "ஆடைகள்", "சென்னையிலிருந்து துபாய்", "இந்த மாதம்", "3 lakh", "Sea freight"),
    ("லட்சுமி", "partway", "மசாலா", "கொச்சியிலிருந்து சிங்கப்பூர்", "", "", "Air freight"),
    ("செல்வராஜ்", "call", "இயந்திர பாகங்கள்", "கோயம்புத்தூரிலிருந்து ஓமன்", "அடுத்த வாரம்", "5 lakh", "Sea freight"),
    ("கவிதா", "no_call", "கைத்தறி துணிகள்", "மதுரையிலிருந்து லண்டன்", "அடுத்த ஆண்டு", "1 lakh", "Air freight"),
    ("பாலமுருகன்", "price", "தேங்காய் பொருட்கள்", "", "", "", "Sea freight"),
    ("Suresh Nair", "call", "Rubber products", "Kochi to Jebel Ali", "This month", "4.5 lakh", "Sea freight"),
    ("Farzana Begum", "person", "Cosmetics", "", "", "1 lakh", "Air freight"),
    ("Ganesh Iyer", "partway", "Pharma supplies", "Chennai to Nairobi", "", "7 lakh", "Air freight"),
    ("Revathi Mohan", "silent", "", "", "", "", ""),
    ("Joseph Antony", "no_call", "Granite slabs", "Chennai to Sydney", "Not decided", "10 lakh", "Sea freight"),
]
OUTREACH = [
    ("Harish Reddy", "call", "Electronics", "Bengaluru to Frankfurt", "Next week", "5 lakh", "Air freight"),
    ("Nandhini Selvam", "partway", "Cotton yarn", "Erode to Dhaka", "", "2 lakh", "Road freight"),
    ("Mohammed Faisal", "call", "Dry fruits", "Mumbai to Chennai", "Today", "80,000", "Road freight"),
    ("Lavanya Krishnan", "price", "Handicrafts", "", "", "50,000", "Courier"),
    ("Prakash Shetty", "no_call", "Coffee beans", "Mangaluru to Hamburg", "In June", "9 lakh", "Sea freight"),
    ("Sangeetha Ravi", "stop", "", "", "", "", ""),
    ("Dinesh Pillai", "call", "Cashew kernels", "Kollam to Rotterdam", "This month", "6 lakh", "Sea freight"),
    ("Aisha Khan", "person", "Fashion accessories", "", "", "", "Customs clearance"),
    ("Manoj Chandran", "silent", "", "", "", "", ""),
    ("Keerthana Bala", "no_call", "Organic food", "Salem to Toronto", "Next quarter", "3 lakh", "Sea freight"),
    ("அருள்", "call", "வாழைப்பழங்கள்", "திருச்சியிலிருந்து துபாய்", "இந்த வாரம்", "2.5 lakh", "Reefer container"),
    ("மலர்விழி", "partway", "பட்டுப் புடவைகள்", "காஞ்சிபுரத்திலிருந்து சிங்கப்பூர்", "", "", "Air freight"),
    ("ரமேஷ்", "person", "மோட்டார் பம்புகள்", "", "", "4 lakh", "Sea freight"),
    ("சுதா", "no_call", "பித்தளைப் பொருட்கள்", "கும்பகோணத்திலிருந்து மலேசியா", "பிறகு பார்க்கலாம்", "", "Sea freight"),
    ("குமார்", "call", "காய்கறிகள்", "மதுரையிலிருந்து கொழும்பு", "நாளை", "1 lakh", "Air freight"),
    ("Vivek Sharma", "call", "Steel fittings", "Chennai to Kuwait", "In two weeks", "7.5 lakh", "Sea freight"),
    ("Pooja Menon", "price", "Ayurvedic products", "", "", "1.2 lakh", "Air freight"),
    ("Sathish Kannan", "partway", "Paper products", "Sivakasi to Kandy", "", "90,000", "Sea freight"),
    ("Fathima Noor", "no_call", "Dates", "Chennai to Madurai", "Unsure", "30,000", "Road freight"),
    ("Ashok Subramani", "call", "Solar panels", "Chennai to Male", "Next month", "12 lakh", "Sea freight"),
]
TEST = [
    ("Test Lead One", "call", "Books", "Delhi to Chennai", "This week", "40,000", "Road freight"),
    ("Test Lead Two", "no_call", "Tiles", "Morbi to Chennai", "In April", "2 lakh", "Road freight"),
    ("Test Lead Three", "stop", "", "", "", "", ""),
    ("Test Lead Four", "price", "Bicycles", "", "", "", "Sea freight"),
    ("Test Lead Five", "person", "Medical devices", "", "", "3 lakh", "Air freight"),
    ("Test Lead Six", "partway", "Plastic moulds", "Pune to Hosur", "", "", "Road freight"),
    ("Test Lead Seven", "silent", "", "", "", "", ""),
    ("சோதனை ஒன்று", "call", "அரிசி", "தஞ்சாவூரிலிருந்து துபாய்", "இந்த மாதம்", "5 lakh", "Sea freight"),
    ("சோதனை இரண்டு", "no_call", "பூக்கள்", "ஓசூரிலிருந்து லண்டன்", "அடுத்த மாதம்", "", "Air freight"),
    ("Test Lead Ten", "call", "Sports goods", "Chennai to Bangkok", "Next week", "1.8 lakh", "Sea freight"),
]
SAMPLES = ([("ad_agent", "Sample ad campaign", row) for row in AD]
           + [("outreach_agent", "Sample outreach campaign", row) for row in OUTREACH]
           + [("test", "Routing test", row) for row in TEST])
PHONES = [f"9190000990{i:02d}" for i in range(len(SAMPLES))]
NO_CONSENT = {8, 38, 46}  # these wrote to us but never opted in to follow-ups
BOTH_SOURCES = {0, 3, 10}  # the Ad and Outreach agents both found these: one record each


def _never_publish(mapper, connection, target: m.OutboxEvent) -> None:
    target.published_at = utcnow()


def load(engine: Engine) -> None:
    clear(engine)
    saved_key, kit.resolve_key = kit.resolve_key, lambda session: (None, None)  # script only
    event.listen(m.OutboxEvent, "before_insert", _never_publish)
    try:
        for index, (phone, (source, campaign, row)) in enumerate(zip(PHONES, SAMPLES, strict=True)):
            _add(engine, index, phone, source, campaign, row)
    finally:
        event.remove(m.OutboxEvent, "before_insert", _never_publish)
        kit.resolve_key = saved_key


def _add(engine: Engine, index: int, phone: str, source: str, campaign: str, row: tuple) -> None:
    name, outcome, requirement, route, timeline, budget, service = row
    tamil = any("\u0b80" <= char <= "\u0bff" for char in name)
    consent = index not in NO_CONSENT
    extra = {"ad_agent": {"campaign_id": "CMP-AD-01", "ad_platform": "Instagram", "ad_id": f"AD-{index:03d}",
                          "ad_name": "Ship with CargoFlow", "location": "Chennai"},
             "outreach_agent": {"campaign_id": "CMP-OUT-01", "company": f"Sample Traders {index:02d}",
                                "designation": "Owner", "industry": "Exports", "outreach_channel": "email",
                                "website": f"https://sample{index:02d}.example.test"}}.get(source, {})
    lead = intake.LeadIn(phone=phone, name=name, source=source, campaign=campaign, opted_in=consent,
                         email=f"lead{index:02d}@example.test", lead_id=f"SAMPLE-{index:02d}",
                         context=f"Enquiry about {service.lower()}" if service else "General enquiry",
                         language="ta" if tamil else "en", product_interest=service or None,
                         budget=budget or None, timeline=timeline or None, **extra)
    intake.receive_lead(engine, lead, "mock")
    if index in BOTH_SOURCES:
        intake.receive_lead(engine, lead.model_copy(update={"source": "outreach_agent"}), "mock")
    texts = (TAMIL if tamil else ENGLISH)[outcome]
    if texts and not consent:  # no introduction was sent to them, so they write first
        texts = ["வணக்கம்" if tamil else "Hi", *texts]
    for text in texts:
        conversations.receive(engine, phone, name, text.format(r=requirement, w=route, t=timeline), None)

    with Session(engine) as session, session.begin():
        conv = session.scalar(select(m.Conversation).where(m.Conversation.phone == phone))
        if tamil:
            conv.language = "ta"
        extra = {k: v for k, v in (("budget", budget), ("product_interest", service)) if v}
        conv.answers = {**conv.answers, **extra}
        conv.lead = {**conv.lead, "interest_level": INTEREST[outcome], "followup_consent": consent}
        if not consent:
            conv.followups_sent = 99


def clear(engine: Engine) -> None:
    for phone in PHONES:
        conversations.delete_person(engine, phone)


def main() -> None:
    engine = make_engine()
    if "--clear" in sys.argv:
        clear(engine)
        print("Sample leads removed.")
        return
    load(engine)
    asyncio.run(conversations.send_pending(engine, MockProvider()))
    print(f"Added {len(SAMPLES)} sample leads. See the WhatsApp Agent page.")


if __name__ == "__main__":
    main()
