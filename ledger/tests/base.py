from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from ledger.models import Bill, Client, Document, Party


@override_settings(
    OPENAI_CHAT_API_KEY="", RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="", RAZORPAY_WEBHOOK_SECRET=""
)
class LedgerCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("owner")
        cls.team = Client.objects.create(name="North", owner=cls.user)
        cls.other = Client.objects.create(name="South")
        cls.doc = Document.objects.create(client=cls.team, name="file", digest="a")
        cls.party = Party.objects.create(client=cls.team, name="Acorn")

    def bill(self, number="INV-101", **kwargs):
        fields = dict(
            kind="receivable",
            total=Decimal("100.10"),
            issued=date(2024, 4, 2),
            due=date(2024, 4, 30),
            category="sales",
            party=self.party,
            document=self.doc,
        )
        return Bill.objects.create(number=number, **{**fields, **kwargs})


def audio_fixture(seconds=1):
    import wave
    from io import BytesIO

    audio = BytesIO()
    with wave.open(audio, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(bytes(16000 * seconds))
    return audio.getvalue()
