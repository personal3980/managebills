import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

money = dict(max_digits=16, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
currency = dict(max_length=3, default="INR", validators=[RegexValidator(r"^[A-Z]{3}$")])


class Plan(models.Model):
    name = models.CharField(max_length=80, unique=True)
    price = models.DecimalField(**money)
    currency = models.CharField(**currency)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Client(models.Model):
    name = models.CharField(max_length=160)
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, blank=True, null=True
    )
    plan = models.ForeignKey(Plan, blank=True, null=True, on_delete=models.SET_NULL)
    currency = models.CharField(**currency)
    fiscal_month = models.PositiveSmallIntegerField(
        default=4, validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    active = models.BooleanField(default=True)
    demo_until = models.DateTimeField(null=True, blank=True, editable=False)
    namespace = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    @property
    def available(self):
        return self.active and (not self.demo_until or self.demo_until > timezone.now())

    def __str__(self):
        return self.name


class Document(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    digest = models.CharField(max_length=64)
    created = models.DateTimeField(auto_now_add=True)
    strategy = models.CharField(max_length=32)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["client", "digest"], name="unique_document")]


class Party(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    name = models.CharField(max_length=160)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["client", "name"], name="unique_party")]

    def __str__(self):
        return self.name


class Bill(models.Model):
    KINDS = [("receivable", "Receivable"), ("payable", "Payable")]
    CATEGORIES = [(v, v.title()) for v in ("sales", "purchases", "expense", "income", "asset")]
    INTERVALS = [(v, v.title()) for v in ("none", "weekly", "monthly", "quarterly", "yearly")]
    party = models.ForeignKey(Party, on_delete=models.CASCADE)
    document = models.ForeignKey(Document, on_delete=models.CASCADE)
    number = models.CharField(max_length=80)
    kind = models.CharField(max_length=12, choices=KINDS)
    category = models.CharField(max_length=15, choices=CATEGORIES)
    issued = models.DateField()
    issued_time = models.TimeField(null=True, blank=True)
    due = models.DateField(db_index=True)
    total = models.DecimalField(**money)
    description = models.TextField(blank=True)
    recurring = models.CharField(max_length=12, choices=INTERVALS, default="none")
    indexed = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["party", "kind", "number"], name="unique_bill"),
            models.CheckConstraint(condition=models.Q(total__gt=0), name="positive_bill"),
            models.CheckConstraint(
                condition=models.Q(due__gte=models.F("issued")), name="valid_dates"
            ),
        ]

    def __str__(self):
        return self.number


class Settlement(models.Model):
    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="settlements")
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    amount = models.DecimalField(**money)


class Dispute(models.Model):
    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="disputes")
    opened = models.DateField()
    resolved = models.DateField(null=True, blank=True)
    amount = models.DecimalField(**money)
    reason = models.CharField(max_length=240, blank=True)


class Payment(models.Model):
    """Checkout purchases, separate from settlements against customer bills."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    amount = models.DecimalField(**money)
    currency = models.CharField(**currency)
    stripe_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=20, default="pending")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)


class PaymentEvent(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE)
    event_id = models.CharField(max_length=255, unique=True)
    kind = models.CharField(max_length=80)
    created = models.DateTimeField(auto_now_add=True)


class Passage(models.Model):
    """Verbatim text for supporting documents that contain no bill rows."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE)
    text = models.TextField()
    indexed = models.CharField(max_length=100, blank=True)


class JournalEntry(models.Model):
    """Balanced adjustments for facts that invoices alone cannot establish."""

    ACCOUNTS = [
        (v, v.title())
        for v in (
            "cash",
            "receivables",
            "payables",
            "inventory",
            "asset",
            "capital",
            "loans",
            "sales",
            "income",
            "purchases",
            "expense",
        )
    ]
    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    debit = models.CharField(max_length=16, choices=ACCOUNTS)
    credit = models.CharField(max_length=16, choices=ACCOUNTS)
    amount = models.DecimalField(**money)
    memo = models.CharField(max_length=180)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(debit=models.F("credit")), name="distinct_accounts"
            )
        ]


class RetiredIndex(models.Model):
    """Keep only a random namespace until Chroma confirms a deletion."""

    namespace = models.UUIDField(primary_key=True)
