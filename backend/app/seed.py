"""Seed realistic demo data: Humsafar Travels fleet, completed multilingual
reviews with synthetic stereo WAV recordings, and a live queue of pending jobs.

Run: python -m app.seed
"""
import asyncio
import math
import random
import struct
from datetime import datetime, timedelta, timezone

from .database import SessionLocal
from .models import (PLAN_QUOTAS, Bus, CallJob, CallReview, CallStatus, Operator,
                     PlanTier, RoutingMode, User, UserRole, Sentiment, TriggerReason,
                     Trip)
from .redis_client import save_transcript
from .storage import put_recording
from .voice.recorder import BYTES_PER_FRAME, SAMPLE_RATE

random.seed(42)

ROUTES = ["Aurangabad to Pune", "Aurangabad to Mumbai", "Nagpur to Pune", "Aurangabad to Hyderabad"]
BUSES = [
    ("MH-20-BL-4512", "AC Sleeper 2x1"),
    ("MH-20-BL-7823", "AC Seater 2x2"),
    ("MH-20-BL-3390", "Volvo Multi-Axle AC Sleeper"),
    ("MH-20-BL-9051", "AC Sleeper 2x1"),
    ("MH-04-DR-2211", "Non-AC Seater 2x2"),
    ("MH-20-BL-5544", "Bharat Benz AC Sleeper"),
]
DRIVERS = ["Ramesh Pawar", "Santosh Jadhav", "Vijay Shinde", "Prakash More", "Anil Kadam", "Sunil Bhosale"]

PASSENGERS = [
    "Aarav Deshmukh", "Priya Kulkarni", "Rohit Patil", "Sneha Joshi", "Amit Chavan",
    "Pooja Gavande", "Kunal Shinde", "Meera Kadam", "Sagar More", "Anita Pawar",
    "Vikram Jadhav", "Neha Bhosale", "Rahul Mane", "Shreya Kale", "Nikhil Sapkal",
    "Divya Wagh", "Omkar Thakur", "Ritika Sharma", "Vishal Verma", "Kavita Iyer",
    "Manish Gupta", "Swati Nair", "Akshay Mehta", "Shruti Rao", "Harsh Solanki",
    "Tanvi Kher", "Yash Chauhan", "Ishita Bose", "Varun Reddy", "Asha Naidu",
]

TRANSCRIPTS = [
    # (language, transcript turns, rating, sentiment, tags)
    ("hi-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Bahut accha raha safar. Bus time pe thi aur neend bhi achhi aayi."),
        ("agent", "That's wonderful to hear! How was the AC cooling and cleanliness inside the bus?"),
        ("passenger", "AC bilkul theek tha, blanket bhi saaf tha. Koi shikayat nahi hai."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 5, Sentiment.POSITIVE, ["NONE"]),
    ("hi-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Theek tha tha. Lekin bus aadha ghanta late pahunchi Pune."),
        ("agent", "I sincerely apologize for the delay. How was the behavior of the driver and staff?"),
        ("passenger", "Staff achha tha, koi problem nahi. Bas late hua tha."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 3, Sentiment.NEUTRAL, ["LATE_ARRIVAL"]),
    ("hi-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Bahut kharab experience tha! Driver bahut tez aur laparwahi se gaadi chala raha tha. Hum sab dar gaye the."),
        ("agent", "I am extremely sorry to hear this. Your safety is our top priority and I am escalating this to our fleet supervisor immediately."),
        ("passenger", "Haan please action lo. Overtake bhi bahut dangerous kar raha tha."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 1, Sentiment.URGENT, ["RASH_DRIVING"]),
    ("mr-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Pravas changla hota, pan AC khup thanda hota. Raatri janvla."),
        ("agent", "I apologize for the discomfort with the AC. How was the cleanliness of the bus?"),
        ("passenger", "Bus swachh hoti, staff pan changla. Fakta AC cha issue hota."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 3, Sentiment.NEUTRAL, ["AC_COOLING"]),
    ("hi-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Bus gandi thi, seat pe kachra pada tha aur bahut buri smell aa rahi thi."),
        ("agent", "I sincerely apologize for the poor cleanliness. This is below our standards and I am reporting it right away."),
        ("passenger", "Aur conductor bhi rude tha jab maine complain ki."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 2, Sentiment.NEGATIVE, ["CLEANLINESS", "STAFF_BEHAVIOR"]),
    ("en-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "It was quite good actually. The berths were comfortable and we reached on time."),
        ("agent", "That's wonderful to hear! How was the AC cooling and cleanliness inside the bus?"),
        ("passenger", "Everything was clean, AC was fine. No complaints at all."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 4, Sentiment.POSITIVE, ["NONE"]),
    ("hi-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Mera bag hi nahi mila! Conductor ne galat stop pe utar diya kisi aur ko de diya shayad. Mere saamaan mein laptop tha!"),
        ("agent", "I am extremely sorry — I understand how serious this is. I am escalating this to our supervisor right now and they will call you within the hour."),
        ("passenger", "Please jaldi karwana, bahut important hai."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 1, Sentiment.URGENT, ["LOST_LUGGAGE"]),
    ("hi-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Boarding mein bahut confusion tha. Seat number kisi aur ko bhi allot hui thi, aadha ghanta waste hua."),
        ("agent", "I sincerely apologize for the boarding chaos. How was the rest of the journey?"),
        ("passenger", "Baaki sab theek tha, driving smooth thi."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 3, Sentiment.NEUTRAL, ["BOARDING_ISSUE"]),
    ("mr-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "Khup chan pravas! Driver polite hota ani bus velet pohochli."),
        ("agent", "That's wonderful to hear! Thank you for traveling with us."),
        ("passenger", "Nakkich parat travel karen. Dhanyavad!"),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 5, Sentiment.POSITIVE, ["NONE"]),
    ("hi-IN", [
        ("agent", "Namaste {name}, this is an automated feedback call from Humsafar Travels regarding your {route} journey on bus {bus}. How was your overall travel experience?"),
        ("passenger", "AC bilkul kaam nahi kar raha tha. June ki garmi mein pura rasta paseene se bheeg gaye. Bahut bura haal tha."),
        ("agent", "I sincerely apologize — a non-working AC in this heat is unacceptable. I am flagging this bus for immediate maintenance inspection."),
        ("passenger", "Haan please, agli baar aisa nahi hona chahiye."),
        ("agent", "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"),
    ], 2, Sentiment.NEGATIVE, ["AC_COOLING"]),
]

SUMMARIES = {
    5: "Passenger had an excellent journey with no complaints. Praised punctuality and comfort.",
    4: "Passenger had a good journey overall. No significant issues reported.",
    3: "Passenger had an average journey with some concerns that need attention.",
    2: "Passenger reported a poor experience with clear complaints requiring follow-up.",
    1: "Passenger reported a severe issue requiring urgent supervisor intervention.",
}


def synth_tone_pcm(freq: float, seconds: float, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Generate a soft sine tone as pcm16 — synthetic voice placeholder audio."""
    n = int(sample_rate * seconds)
    out = bytearray()
    for i in range(n):
        # gentle amplitude envelope to avoid clicks
        envelope = min(1.0, i / 400, (n - i) / 400)
        val = int(6000 * envelope * math.sin(2 * math.pi * freq * i / sample_rate))
        out += struct.pack("<h", val)
    return bytes(out)


def make_stereo_wav(transcript: list[tuple[str, str]]) -> bytes:
    """Build a stereo WAV: passenger speech on LEFT, agent on RIGHT, with gaps."""
    left = bytearray()
    right = bytearray()
    gap = b"\x00" * BYTES_PER_FRAME * 25  # 500ms

    for speaker, text in transcript:
        duration = max(1.2, len(text) / 22.0)
        freq = 180 if speaker == "passenger" else 260
        tone = synth_tone_pcm(freq + random.uniform(-15, 15), duration)
        if speaker == "passenger":
            left += tone
            right += b"\x00" * len(tone)
        else:
            right += tone
            left += b"\x00" * len(tone)
        left += gap
        right += gap

    # align channel lengths and interleave
    n = min(len(left), len(right)) // 2 * 2
    left, right = left[:n], right[:n]
    interleaved = bytearray()
    for i in range(0, n, 2):
        interleaved += left[i:i + 2] + right[i:i + 2]

    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(interleaved))
    return buf.getvalue()


async def seed():
    from .config import settings
    if settings.environment == "production":
        raise RuntimeError("demo seed data is disabled when ENVIRONMENT=production")
    async with SessionLocal() as db:
        from sqlalchemy import select
        existing = (await db.execute(select(Operator).where(Operator.slug == "humsafar-travels"))).scalars().first()
        if existing:
            print("Seed data already present — skipping.")
            return

        operator = Operator(
            name="Humsafar Travels", slug="humsafar-travels",
            routing_mode=RoutingMode.ALL_VOICE,
            caller_id_pool=["+912071204801", "+912071204802", "+912071204803"],
            max_cps=3, max_concurrency=50, monthly_minute_quota=PLAN_QUOTAS[PlanTier.STARTER],
            minute_credit_seconds=PLAN_QUOTAS[PlanTier.STARTER] * 60,
            plan_tier=PlanTier.STARTER,
            escalation_webhook_url="https://webhook.site/humsafar-escalations",
            escalation_phone="+919876543210",
        )
        db.add(operator)
        await db.flush()

        # demo login accounts (documented in README — change passwords in production!)
        from .auth import hash_password
        db.add(User(operator_id=operator.id, email="demo@humsafar.in", full_name="Demo Owner",
                    password_hash=hash_password("demo1234"), role=UserRole.OWNER))
        db.add(User(operator_id=operator.id, email="supervisor@humsafar.in", full_name="Shift Supervisor",
                    password_hash=hash_password("super1234"), role=UserRole.SUPERVISOR))

        buses = []
        for number, btype in BUSES:
            bus = Bus(operator_id=operator.id, bus_number=number, bus_type=btype,
                      default_route=random.choice(ROUTES))
            db.add(bus)
            buses.append(bus)
        await db.flush()

        now = datetime.now(timezone.utc)

        # ---- completed reviews over the past 10 days ----
        for i in range(30):
            lang, tpl, rating, sentiment, tags = random.choice(TRANSCRIPTS)
            days_ago = random.uniform(0.2, 10)
            created = now - timedelta(days=days_ago)
            bus = random.choice(buses)
            route = random.choice(ROUTES)
            driver = DRIVERS[buses.index(bus) % len(DRIVERS)]
            name = PASSENGERS[i % len(PASSENGERS)]

            sched = created - timedelta(hours=8)
            actual = sched + timedelta(minutes=random.choice([0, 10, 25, 40, 70]))
            trip = Trip(
                operator_id=operator.id, bus_id=bus.id,
                external_trip_code=f"TRP-{1000+i}", route_name=route,
                driver_name=driver, conductor_name=random.choice(["Suresh Mane", "Ganesh Kale", None]),
                scheduled_arrival=sched, actual_arrival=actual,
                delay_minutes=int((actual - sched).total_seconds() // 60),
                created_at=created,
            )
            db.add(trip)
            await db.flush()

            transcript_turns = []
            ts = 0
            for speaker, text_tpl in tpl:
                text = text_tpl.format(name=name.split()[0], route=route, bus=bus.bus_number)
                transcript_turns.append({"speaker": speaker, "text": text, "timestamp_ms": ts})
                ts += int(max(1.2, len(text) / 22.0) * 1000) + 500

            wav = make_stereo_wav([(s, t["text"]) for (s, _), t in zip(tpl, transcript_turns)])
            job = CallJob(
                operator_id=operator.id, trip_id=trip.id,
                passenger_name=name,
                passenger_phone=f"+9198{random.randint(10000000, 99999999)}",
                seat_number=f"{random.choice('SLU')}{random.randint(1, 30)}",
                preferred_language=lang,
                trigger_reason=TriggerReason.STANDARD_POST_TRIP,
                scheduled_at=created, status=CallStatus.COMPLETED,
                attempt_count=1, caller_id_used=random.choice(operator.caller_id_pool),
                plivo_call_uuid=f"seed-{i:04d}",
                connected_seconds=random.randint(35, 62),
                billed_seconds=60,
                created_at=created, updated_at=created,
            )
            db.add(job)
            await db.flush()

            key = f"recordings/{operator.id}/{job.id}.wav"
            await asyncio.to_thread(put_recording, key, wav)
            job.recording_s3_key = key
            job.connected_seconds = int(len(wav) / 4 / SAMPLE_RATE)  # stereo 16-bit = 4 bytes/sample

            urgent = rating == 1 or bool({"LOST_LUGGAGE", "RASH_DRIVING"}.intersection(tags))
            review = CallReview(
                call_job_id=job.id, operator_id=operator.id, bus_id=bus.id,
                rating=rating,
                sentiment=Sentiment.URGENT if urgent else sentiment,
                issue_tags=tags, urgent_escalation=urgent,
                detected_language=lang, transcript=transcript_turns,
                ai_summary=SUMMARIES[rating] + (f" Issues: {', '.join(t for t in tags if t != 'NONE')}." if tags != ["NONE"] else ""),
                created_at=created + timedelta(minutes=2),
            )
            db.add(review)

        # bias a couple of buses toward specific issues so the leaderboard tells a story:
        # (bus 4512 -> AC_COOLING pattern emerges from random + seeded mix)

        # ---- live queue: 15 pending jobs ----
        for j in range(15):
            bus = random.choice(buses)
            route = random.choice(ROUTES)
            sched = now - timedelta(hours=1)
            trip = Trip(
                operator_id=operator.id, bus_id=bus.id,
                external_trip_code=f"TRP-LIVE-{j}", route_name=route,
                driver_name=DRIVERS[buses.index(bus) % len(DRIVERS)],
                scheduled_arrival=sched, actual_arrival=sched + timedelta(minutes=15),
                delay_minutes=15, created_at=now - timedelta(minutes=50),
            )
            db.add(trip)
            await db.flush()
            status = [CallStatus.QUEUED] * 9 + [CallStatus.DIALING, CallStatus.IN_PROGRESS,
                                                CallStatus.NO_ANSWER, CallStatus.WHATSAPP_SENT,
                                                CallStatus.QUEUED, CallStatus.QUEUED]
            job = CallJob(
                operator_id=operator.id, trip_id=trip.id,
                passenger_name=PASSENGERS[(j + 15) % len(PASSENGERS)],
                passenger_phone=f"+9197{random.randint(10000000, 99999999)}",
                seat_number=f"U{j+1}", preferred_language=random.choice(["hi-IN", "mr-IN", "en-IN"]),
                trigger_reason=TriggerReason.STANDARD_POST_TRIP,
                scheduled_at=now - timedelta(minutes=random.randint(0, 20)),
                status=status[j % len(status)],
                attempt_count=random.randint(0, 1),
                created_at=now - timedelta(minutes=45),
            )
            db.add(job)

        await db.commit()
        print("Seeded: 1 operator, 6 buses, 30 completed reviews (with WAV recordings), 15 queued/live jobs.")


if __name__ == "__main__":
    asyncio.run(seed())
