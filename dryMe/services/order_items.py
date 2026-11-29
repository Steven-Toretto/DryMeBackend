"""
Order lines: building an order out of the services a customer picked.

A customer can mix services priced by weight (per_kg) and services priced each (per_item) in one order.
  per_item  the price is known now: rate x quantity.
  per_kg    the customer says roughly how much laundry (a load size) and sees no price. The shop weighs it
            at pickup and the price is worked out then (see services/weigh_in.py).
So an order with a per-kg line starts with no total ("estimate" = awaiting the weigh-in), and an order with
only per-item lines is priced straight away.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from ..models import Order, OrderItem

CENT = Decimal("0.01")


def money(value):
    """Round to whole cents the way every other price in the app does (half up)."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


@transaction.atomic
def create_order(*, user, shop, items, **fields):
    """
    items: [{"service": Service, "quantity": int | None, "load_size": str}], already validated.
    fields: customer_phone, customer_location, customer_notes, pickup_*, ...
    """
    lines = []
    for entry in items:
        service = entry["service"]
        per_item = service.pricing_type == "per_item"
        quantity = entry.get("quantity") if per_item else None
        lines.append({
            "service": service,
            "per_item": per_item,
            "quantity": quantity,
            "load_size": "" if per_item else entry.get("load_size", ""),
            "line_total": money(service.price * quantity) if per_item else None,
        })

    awaiting = any(not line["per_item"] for line in lines)
    total = None if awaiting else sum((line["line_total"] for line in lines), Decimal("0.00"))

    order = Order.objects.create(
        user=user,
        shop=shop,
        service=lines[0]["service"],          # the first service stands for the order wherever one name is needed
        total_price=total,
        price_status="estimate" if awaiting else "final",
        **fields,
    )

    OrderItem.objects.bulk_create(
        OrderItem(
            order=order,
            service=line["service"],
            service_name=line["service"].name,
            category=line["service"].category,
            pricing_type=line["service"].pricing_type,
            unit_price=line["service"].price,
            quantity=line["quantity"],
            load_size=line["load_size"],
            line_total=line["line_total"],
        )
        for line in lines
    )
    return order
