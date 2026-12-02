import os
import uuid
from decimal import Decimal, ROUND_HALF_UP

from django.db import models
from django.contrib.auth.models import AbstractUser
from django.utils.text import slugify


# =============================
# 👤 CUSTOM USER
# =============================
class User(AbstractUser):

    ROLE_CHOICES = (
        ("customer", "Customer"),
        ("owner", "Owner"),
    )

    
    username = models.CharField(
        max_length=150,
        blank=False,
    )

    #Email is now unique — it's the login field
    email = models.EmailField(
        unique=True,
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default="customer",
    )

    # 📞 Phone
    phone = models.CharField(
        max_length=15,
        blank=False,
        null=False,
    )

    # 📍 Location
    location = models.CharField(
        max_length=255,
        blank=False,
        null=False,
    )

    # Tell Django to use email as the unique identifier for auth
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username"]

    def __str__(self):
        return f"{self.username} ({self.email})"


# =============================
# 🖼️ SAFE SHOP IMAGE UPLOAD
# =============================
def shop_image_upload(instance, filename):

    name, ext = os.path.splitext(filename)
    safe_name = slugify(name)
    unique_name = f"{safe_name}-{uuid.uuid4().hex[:8]}"

    return f"shops/{unique_name}{ext}"


# =============================
# 🏪 SHOP MODEL
# =============================
class Shop(models.Model):

    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="shops",
    )

    name = models.CharField(max_length=255)
    location = models.CharField(max_length=255)
    description = models.TextField()

    # 📍 Exact GPS pin for the shop itself — lets customers see and
    # navigate to the real spot instead of just a typed neighborhood
    # name. FloatField (not DecimalField) deliberately, to avoid the
    # same over-precision rejection bug we hit with Order.pickup_lat/lng.
    lat = models.FloatField(blank=True, null=True)
    lng = models.FloatField(blank=True, null=True)

    image = models.ImageField(
        upload_to=shop_image_upload,
        blank=True,
        null=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name


# =============================
# 🧺 SERVICE MODEL
# =============================
class Service(models.Model):

    shop = models.ForeignKey(
        Shop,
        on_delete=models.CASCADE,
        related_name="services",
    )

    name = models.CharField(max_length=100)

    # 💲 How this service is priced. "per_kg" — regular wash/dry-clean
    # by weight. "per_item" — suits, duvets, curtains, anything priced
    # per piece rather than by weight.
    PRICING_TYPE_CHOICES = (
        ("per_kg", "Per Kg"),
        ("per_item", "Per Item"),
    )

    pricing_type = models.CharField(
        max_length=10,
        choices=PRICING_TYPE_CHOICES,
        default="per_kg",
    )

    # Price per kg (if pricing_type="per_kg") or price per item
    # (if pricing_type="per_item") — same field, meaning depends on type.
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    def __str__(self):
        return f"{self.name} - {self.shop.name}"


# =============================
# 📦 ORDER MODEL
# =============================
class Order(models.Model):

    STATUS_CHOICES = (
        ("pending", "Pending"),
        ("confirmed", "Confirmed"),
        ("picked_up", "Picked up"),
        ("washing", "Washing"),
        ("completed", "Completed"),
        ("out_for_delivery", "Out for delivery"),
        ("delivered", "Delivered"),
        ("declined", "Declined"),
        ("cancelled", "Cancelled"),
    )

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="orders",
    )

    shop = models.ForeignKey(
        Shop,
        on_delete=models.CASCADE,
        related_name="orders",
    )

    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
    )

    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
    )

    # Used instead of weight when the service is priced per item
    # (e.g. "3 suits").
    quantity = models.PositiveIntegerField(
        blank=True,
        null=True,
    )

    # 💰 Auto-calculated total
    total_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )

    # 💲 The service rate (per kg / per item) agreed when the order was placed. Later changes
    # to the shop's price list never touch an existing order.
    unit_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )

    # ⚖️ Weigh-in (per-kg orders booked through the app).
    # The customer books with an ESTIMATE. The shop weighs the laundry at pickup and enters the real
    # weight; `weight` and `total_price` then hold the weighed figures, and the booked estimate stays
    # here for comparison.
    #   estimate        awaiting weigh-in            -> customer can't pay yet
    #   needs_approval  weighed, over the margin     -> customer must accept (or cancel) first
    #   final           payable                      -> per-item orders, weighed orders within the margin,
    #                                                   and every order that existed before weigh-ins
    PRICE_STATUS_CHOICES = (
        ("estimate", "Estimate — awaiting weigh-in"),
        ("needs_approval", "Weighed — customer must approve the new price"),
        ("final", "Final"),
    )

    estimated_weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
    )

    estimated_total_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )

    price_status = models.CharField(
        max_length=20,
        choices=PRICE_STATUS_CHOICES,
        default="final",
    )

    weighed_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    price_accepted_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    # 📝 Customer notes (gate code, stain alerts, instructions)
    customer_notes = models.TextField(
        blank=True,
        null=True,
    )

    # 📞 Customer snapshot at time of order
    customer_phone = models.CharField(
        max_length=15,
        blank=True,
        null=True,
    )

    customer_location = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    # 📍 Optional GPS pin — captured from the browser's geolocation at
    # booking time. When present, this is what drivers/owners should use
    # for directions (an exact point), with customer_location kept as a
    # human-readable landmark/detail ("blue gate opposite Java House").
    pickup_lat = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        blank=True,
        null=True,
    )

    pickup_lng = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        blank=True,
        null=True,
    )

    # 🕒 When the shop will collect: a day plus a two-hour window (Nairobi time). Optional, so orders
    # booked before pickup windows existed, or by an older app, stay valid. See services/pickup.py.
    pickup_date = models.DateField(
        blank=True,
        null=True,
    )

    pickup_slot = models.CharField(
        max_length=5,
        blank=True,
        default="",
    )

    # 💳 Payment status
    PAYMENT_STATUS_CHOICES = (
        ("unpaid", "Unpaid"),
        ("pending_payment", "Pending Payment"),
        ("paid", "Paid"),
        ("failed", "Failed"),
    )

    payment_status = models.CharField(
        max_length=20,
        choices=PAYMENT_STATUS_CHOICES,
        default="unpaid",
    )


    # Receipt of the attempt that settled this order (copied from PaymentAttempt on success)
    mpesa_transaction_code = models.CharField(max_length=50, blank=True, null=True)

    # 🚦 Order status
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
    )

    # ❌ Why the owner declined the order (required when status="declined")
    decline_reason = models.TextField(
        blank=True,
        null=True,
    )

    # 💸 Flags a declined order that was already paid, so the owner
    # knows to issue a manual M-Pesa refund
    refund_needed = models.BooleanField(default=False)
        # 💰 Settlement snapshot (filled by services.wallet.settle_order)
    # amount_paid = what M-Pesa actually delivered (whole shillings).
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    commission_amount = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    owner_earnings = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    settled_at = models.DateTimeField(blank=True, null=True)

    # 📁 Archive flags (independent per role)
    customer_archived = models.BooleanField(default=False)
    owner_archived = models.BooleanField(default=False)

    # ⏱️ Timeline timestamps
    created_at = models.DateTimeField(auto_now_add=True)

    confirmed_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    washing_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    completed_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    declined_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    cancelled_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    # 🚚 Pickup and delivery of the laundry
    picked_up_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    out_for_delivery_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    delivered_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    class Meta:
        ordering = ["-created_at"]

    def compute_total(self):
        """
        Rate x weight (or x quantity), rounded to cents; None if it can't be priced yet.
        Uses the rate agreed at booking (unit_price), falling back to the service's current
        rate for orders that predate it.
        """
        if not self.service:
            return None

        rate = self.unit_price if self.unit_price is not None else self.service.price

        if self.service.pricing_type == "per_item" and self.quantity:
            raw = Decimal(rate) * Decimal(self.quantity)
        elif self.service.pricing_type == "per_kg" and self.weight:
            raw = Decimal(rate) * Decimal(self.weight)
        else:
            return None

        return raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def is_weigh_in_order(self):
        """True for per-kg orders booked with an estimate (the weigh-in flow applies to them)."""
        return self.estimated_weight is not None

    def save(self, *args, **kwargs):

        is_new = self.pk is None

        # ✅ Price the order ONCE — when it's created (or if it was never priced). Later saves must not
        # re-price it: shops can change their rates at any time, and the total a customer agreed to
        # must not move with them. The only legitimate re-price is a weigh-in, which calls
        # compute_total() explicitly.
        if is_new and self.unit_price is None and self.service:
            self.unit_price = self.service.price

        if is_new or self.total_price is None:
            total = self.compute_total()
            if total is not None:
                self.total_price = total

        # Keep the booked estimate for per-kg orders, to compare the weigh-in against.
        if is_new and self.estimated_weight is not None and self.estimated_total_price is None:
            self.estimated_total_price = self.total_price

        # ✅ Snapshot customer details on creation — only fills in from
        # the profile as a fallback; an explicitly provided per-order
        # phone/location (from the booking form) always wins.
        if is_new and self.user:
            if not self.customer_phone:
                self.customer_phone = self.user.phone
            if not self.customer_location:
                self.customer_location = self.user.location

        super().save(*args, **kwargs)

    def payable_amount(self):
        """Whole-shilling amount sent in the STK push (Daraja takes integers)."""
        return int((self.total_price or Decimal("0")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    def __str__(self):
        return (
            f"{self.user.username} - "
            f"{self.service.name} "
            f"({self.status})"
        )


# =============================
# ⭐ REVIEW MODEL
# =============================
class Review(models.Model):

    # One review per completed order — this is what ties eligibility
    # ("did you actually get laundry back from this shop") to the
    # ability to review at all, and stops one order being reviewed twice.
    order = models.OneToOneField(
        Order,
        on_delete=models.CASCADE,
        related_name="review",
    )

    shop = models.ForeignKey(
        Shop,
        on_delete=models.CASCADE,
        related_name="reviews",
    )

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="reviews",
    )

    rating = models.PositiveSmallIntegerField(
        choices=[(i, str(i)) for i in range(1, 6)],
    )

    comment = models.TextField(
        max_length=1000,
        blank=True,
        null=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username} rated {self.shop.name} {self.rating}★"


# =============================
# 🔔 NOTIFICATION MODEL
# =============================
class Notification(models.Model):
    # Who this notification is for — a customer (order status update)
    # or an owner (new order / new review).
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="notifications",
    )

    NOTIF_TYPE_CHOICES = (
        ("order_confirmed", "Order Confirmed"),
        ("order_washing", "Order Washing"),
        ("order_completed", "Order Completed"),
        ("order_declined", "Order Declined"),
        ("order_cancelled", "Order Cancelled"),
        ("new_review", "New Review"),
        ("wallet_credited", "Earnings Added"),
        ("payout_approved", "Withdrawal Approved"),
        ("payout_paid", "Withdrawal Paid"),
        ("payout_rejected", "Withdrawal Rejected"),
        ("payout_failed", "Withdrawal Failed"),
        ("order_weighed", "Laundry Weighed"),
        ("price_approval", "Price Approval Needed"),
        ("price_accepted", "Price Accepted"),
        ("order_picked_up", "Laundry Picked Up"),
        ("order_delivering", "Out for Delivery"),
        ("order_delivered", "Laundry Delivered"),
    )
    
    notif_type = models.CharField(
        max_length=20,
        choices=NOTIF_TYPE_CHOICES,
    )

    message = models.CharField(max_length=255)

    # Optional links back to the thing this notification is about, so
    # the frontend can navigate there on click. Both optional since a
    # notification might relate to an order, a review, or neither.
    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="notifications",
    )

    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="notifications",
    )

    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"→ {self.user.username}: {self.message}"

# =============================
# 👛 WALLET
# =============================
class Wallet(models.Model):

    # PROTECT: a user holding money can't be hard-deleted by accident.
    owner = models.OneToOneField(User, on_delete=models.PROTECT, related_name="wallet")
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(balance__gte=0), name="wallet_balance_non_negative"),
        ]

    def __str__(self):
        return f"{self.owner.username}: KES {self.balance}"


# =============================
# 💸 PAYOUT (withdrawal request)
# =============================
class Payout(models.Model):

    METHOD_CHOICES = (("mpesa", "M-Pesa"), ("bank", "Bank"))
    STATUS_CHOICES = (
        ("requested", "Requested"),
        ("approved", "Approved"),
        ("paid", "Paid"),
        ("rejected", "Rejected"),
        ("failed", "Failed"),
    )

    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name="payouts")

    # amount = gross, leaves the wallet. fee = snapshotted at request time.
    # net_amount = amount - fee = what you actually send.
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    fee = models.DecimalField(max_digits=10, decimal_places=2)
    net_amount = models.DecimalField(max_digits=10, decimal_places=2)

    method = models.CharField(max_length=10, choices=METHOD_CHOICES)
    destination = models.CharField(max_length=255)  # 2547… for M-Pesa, free text for bank
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="requested")

    reference = models.CharField(max_length=100, blank=True, default="")  # M-Pesa code / bank ref
    reject_reason = models.TextField(blank=True, default="")

    reviewed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_payouts",
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(blank=True, null=True)
    paid_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-requested_at"]
        constraints = [
            # One open payout per owner — enforced by the database, not just the service.
            models.UniqueConstraint(
                fields=["owner"],
                condition=models.Q(status__in=["requested", "approved"]),
                name="one_open_payout_per_owner",
            ),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payout_amount_positive"),
            models.CheckConstraint(condition=models.Q(net_amount__gt=0), name="payout_net_positive"),
            models.CheckConstraint(
                condition=models.Q(net_amount=models.F("amount") - models.F("fee")),
                name="payout_net_equals_amount_minus_fee",
            ),
        ]

    def __str__(self):
        return f"Payout #{self.pk} {self.owner.username} KES {self.amount} ({self.status})"


# =============================
# 📒 WALLET LEDGER (append-only)
# =============================
class WalletTransaction(models.Model):

    TYPE_CHOICES = (
        ("sale_credit", "Sale credit"),
        ("payout_hold", "Payout hold"),
        ("payout_reversal", "Payout reversal"),
        ("adjustment", "Adjustment"),
    )

    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, related_name="transactions")
    type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    amount = models.DecimalField(max_digits=12, decimal_places=2)          # signed
    balance_after = models.DecimalField(max_digits=12, decimal_places=2)

    # SET_NULL: deleting a shop cascades to its orders — the money trail must survive.
    order = models.ForeignKey(
        Order, on_delete=models.SET_NULL, null=True, blank=True, related_name="wallet_transactions",
    )
    payout = models.ForeignKey(
        Payout, on_delete=models.PROTECT, null=True, blank=True, related_name="wallet_transactions",
    )
    note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["order"],
                condition=models.Q(type="sale_credit"),
                name="uniq_sale_credit_per_order",
            ),
            models.UniqueConstraint(
                fields=["payout", "type"],
                condition=models.Q(payout__isnull=False),
                name="uniq_ledger_entry_per_payout_type",
            ),
        ]

    def __str__(self):
        return f"{self.type} {self.amount} → {self.balance_after}"

# =============================
# 📲 PAYMENT ATTEMPT (one row per STK prompt)
# =============================
class PaymentAttempt(models.Model):

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCESSFUL = "successful", "Successful"
        FAILED = "failed", "Failed"

    # SET_NULL, like the wallet ledger: deleting a shop cascades to its orders,
    # but the record of money we received must survive.
    order = models.ForeignKey(
        Order,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="payment_attempts",
    )

    # Safaricom's CheckoutRequestID — the key every webhook is matched on.
    checkout_request_id = models.CharField(max_length=100, unique=True)

    # M-Pesa receipt, filled on success.
    transaction_code = models.CharField(max_length=50, blank=True, null=True)

    # Whole-shilling amount requested in THIS prompt; the webhook's Amount must equal it.
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )

    # Added beyond the spec: set when this attempt succeeded but the money isn't
    # earning anything (a 2nd payment for an already-paid order, or the order was
    # deleted). It's what lets you find double-tap payments to refund.
    refund_needed = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.checkout_request_id} — KES {self.amount} ({self.status})"