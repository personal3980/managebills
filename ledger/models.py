import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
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
    daily_ai_cents = models.PositiveIntegerField(
        default=200, help_text="Per client in US cents. Zero disables AI."
    )
    monthly_ai_cents = models.PositiveIntegerField(default=2000)
    test_only = models.BooleanField(
        default=False, help_text="Available only in Razorpay test mode."
    )

    def __str__(self):
        return self.name


class DemoBudget(models.Model):
    """An anonymous browser's allowance, shared across visits until the demo expires."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    expires_at = models.DateTimeField(db_index=True)
    # Integer billionths of a dollar include outstanding reservations.
    network_hash = models.CharField(max_length=32, blank=True)
    used_nusd = models.PositiveIntegerField(default=0)
    denied = models.BooleanField(default=False)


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
    access_mode = models.CharField(max_length=8, blank=True, editable=False)
    requires_purchase = models.BooleanField(default=False, editable=False)
    demo_until = models.DateTimeField(null=True, blank=True, editable=False)
    demo_budget = models.ForeignKey(
        DemoBudget, null=True, editable=False, on_delete=models.SET_NULL
    )
    namespace = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    closed_through = models.DateField(
        null=True,
        blank=True,
        help_text="Last day of the last closed financial year. Closing is permanent.",
    )

    @property
    def currency_locked(self):
        return self.pk and (
            self.journalentry_set.exists() or Bill.objects.filter(document__client=self).exists()
        )

    def clean(self):
        old = Client.objects.filter(pk=self.pk).first()
        if old and old.currency != self.currency and self.currency_locked:
            raise ValidationError({"currency": "Currency is locked after posting."})
        if (
            old
            and old.closed_through
            and (
                self.fiscal_month != old.fiscal_month
                or not self.closed_through
                or self.closed_through < old.closed_through
            )
        ):
            raise ValidationError("Cannot reopen a closed year or move its fiscal boundaries.")
        if self.closed_through:
            from datetime import timedelta

            if self.closed_through >= timezone.localdate() or (
                self.closed_through + timedelta(days=1)
            ).timetuple()[1:3] != (self.fiscal_month, 1):
                raise ValidationError({"closed_through": "Choose a completed financial year end."})

    def save(self, *args, **kwargs):
        fields = kwargs.get("update_fields")
        if self.pk and (not fields or set(fields) & {"currency", "fiscal_month", "closed_through"}):
            self.clean()
        super().save(*args, **kwargs)

    def check_period(self, day):
        if self.closed_through and day <= self.closed_through:
            raise ValidationError(
                f"Books closed through {self.closed_through}. Choose an open period."
            )

    @property
    def purchase_needed(self):
        from . import razorpay

        return self.requires_purchase or (self.access_mode == "test" and not razorpay.test_mode())

    @property
    def available(self):
        return (
            self.active
            and not self.purchase_needed
            and (not self.demo_until or self.demo_until > timezone.now())
        )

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
    source_type = models.CharField(max_length=24, default="invoice")
    reference = models.CharField(max_length=160, blank=True)
    tax = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    voided_on = models.DateField(null=True, blank=True)
    voided_time = models.TimeField(null=True, blank=True)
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


class BillLine(models.Model):
    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="lines")
    description = models.CharField(max_length=500)
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    rate = models.DecimalField(max_digits=18, decimal_places=4)
    amount = models.DecimalField(**money)


class Settlement(models.Model):
    reversed_on = models.DateField(null=True, blank=True)
    reversed_time = models.TimeField(null=True, blank=True)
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


class PurchaseRequest(models.Model):
    """Permission to start a first checkout, never proof of payment."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    test_mode = models.BooleanField()
    status = models.CharField(
        max_length=8,
        choices=[("pending", "Pending"), ("approved", "Approved"), ("declined", "Declined")],
        default="pending",
        db_index=True,
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True)
    reviewed_by = models.CharField(max_length=150, blank=True)

    class Meta:
        default_permissions = ("view", "change")
        ordering = ["-pk"]

    def __str__(self):
        return f"Purchase request #{self.pk} · {self.client}"


class Payment(models.Model):
    """Checkout purchases, separate from settlements against customer bills."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    amount = models.DecimalField(**money)
    currency = models.CharField(**currency)
    legacy_reference = models.CharField(max_length=255, blank=True)
    razorpay_order_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    razorpay_payment_id = models.CharField(max_length=64, blank=True)
    test_mode = models.BooleanField(default=False)
    refunded_cents = models.PositiveBigIntegerField(default=0)
    dispute_status = models.CharField(max_length=24, blank=True)
    status = models.CharField(max_length=20, default="pending")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Payment #{self.pk} · {self.currency} {self.amount}"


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

    def clean(self):
        if self.client_id and self.date:
            self.client.check_period(self.date)
            if self.client.demo_until:
                raise ValidationError("Choose a permanent workspace.")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Posted journals are immutable. Add an offsetting journal.")
        self.clean()
        super().save(*args, **kwargs)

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


class Operation(models.Model):
    bill = models.ForeignKey(Bill, related_name="operations", on_delete=models.CASCADE)
    request_id = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    action = models.CharField(max_length=20)
    actor = models.CharField(max_length=160)
    detail = models.CharField(max_length=500)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bill", "request_id"], name="unique_bill_operation")
        ]


class ImportJob(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    digest = models.CharField(max_length=64)
    status = models.CharField(max_length=20, default="processing")
    progress = models.PositiveSmallIntegerField(default=0)
    payload = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)


class SecurityCounter(models.Model):
    """Shared fixed windows for request rates and monetary reservations."""

    key = models.CharField(max_length=128, primary_key=True)
    end = models.DateTimeField(db_index=True)
    value = models.PositiveBigIntegerField(default=0)


class EmailChallenge(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    email = models.EmailField(max_length=254)
    digest = models.CharField(max_length=64, blank=True)
    expires = models.DateTimeField(null=True)
    verified = models.BooleanField(default=False)


class PaymentReview(models.Model):
    """One staff decision. A stable request ID also protects retries at Razorpay."""

    payment = models.ForeignKey(Payment, related_name="reviews", on_delete=models.PROTECT)
    request_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    actor = models.CharField(max_length=150)
    action = models.CharField(max_length=12)
    reason = models.CharField(max_length=240)
    amount = models.DecimalField(**money, null=True)
    refunded_before = models.PositiveBigIntegerField(default=0)
    state = models.CharField(max_length=16, default="pending")
    reference = models.CharField(max_length=64, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        permissions = [
            ("review_payment", "Can approve and reject Razorpay orders"),
            ("refund_payment", "Can issue Razorpay refunds"),
        ]
