"""
Run with:  python manage.py test dryMe.test_order_items -v 2

Orders made of lines: a customer can mix services priced by weight (per kg) and services priced each (per item).
  per item  the price is known at booking
  per kg    the customer says roughly how much laundry; the price is set after the shop weighs it
Fixtures (from test_wallet.WalletTestCase): a shop with "Wash", KES 100 per kg.
"""
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from .models import Order, OrderItem, Service, Shop, User
from .test_wallet import WalletTestCase

ORDERS = "/api/orders/"
SERVICES = "/api/services/"


def ok_response(checkout_id):
    return {"ResponseCode": "0", "CheckoutRequestID": checkout_id, "ResponseDescription": "Success"}


class OrderLinesTestCase(WalletTestCase):

    def setUp(self):
        super().setUp()
        self.wash = self.service                                         # per kg, KES 100
        self.suit = Service.objects.create(
            shop=self.shop, name="Suit", pricing_type="per_item", price=Decimal("450.00"), category="dry_cleaning",
        )
        self.shirt = Service.objects.create(
            shop=self.shop, name="Shirt", pricing_type="per_item", price=Decimal("50.00"), category="dry_cleaning",
        )
        self.cust = self.api(self.customer)
        self.shopkeeper = self.api(self.owner)

    def api(self, user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    def booking(self, items, **extra):
        body = {
            "shop_id": self.shop.pk, "items": items,
            "customer_phone": "0722345678", "customer_location": "Kilimani",
        }
        body.update(extra)
        return self.cust.post(ORDERS, body, format="json")

    def book(self, items, **extra):
        resp = self.booking(items, **extra)
        self.assertEqual(resp.status_code, 201, resp.content)
        return Order.objects.get(pk=resp.json()["id"])

    def kg(self, service=None, size="medium"):
        return {"service_id": (service or self.wash).pk, "load_size": size}

    def each(self, service, quantity):
        return {"service_id": service.pk, "quantity": quantity}


# =====================================================================
# booking
# =====================================================================
class BookingTests(OrderLinesTestCase):

    def test_a_per_kg_order_starts_with_no_price(self):
        order = self.book([self.kg()])

        self.assertEqual(order.price_status, "estimate")
        self.assertIsNone(order.total_price)
        self.assertEqual(order.service, self.wash)                          # the first service stands for the order
        line = order.items.get()
        self.assertEqual((line.service_name, line.pricing_type, line.load_size), ("Wash", "per_kg", "medium"))
        self.assertEqual(line.unit_price, Decimal("100.00"))
        self.assertIsNone(line.weight)
        self.assertIsNone(line.line_total)

    def test_a_per_item_order_is_priced_at_once(self):
        order = self.book([self.each(self.suit, 2)])

        self.assertEqual(order.price_status, "final")
        self.assertEqual(order.total_price, Decimal("900.00"))
        line = order.items.get()
        self.assertEqual((line.quantity, line.line_total, line.load_size), (2, Decimal("900.00"), ""))

    def test_several_per_item_services_add_up(self):
        order = self.book([self.each(self.suit, 2), self.each(self.shirt, 3)])
        self.assertEqual(order.total_price, Decimal("1050.00"))             # 2 x 450 + 3 x 50
        self.assertEqual(order.items.count(), 2)

    def test_mixing_per_kg_and_per_item_waits_for_the_weigh_in(self):
        order = self.book([self.kg(), self.each(self.suit, 2)])

        self.assertEqual(order.price_status, "estimate")
        self.assertIsNone(order.total_price)                                # the per-kg part isn't known yet
        suit_line = order.items.get(service=self.suit)
        self.assertEqual(suit_line.line_total, Decimal("900.00"))           # but the per-item part already is
        self.assertIsNone(order.items.get(service=self.wash).line_total)

    def test_a_per_item_order_can_be_paid_straight_away_but_a_mixed_one_cannot(self):
        per_item = self.book([self.each(self.suit, 2)])
        with mock.patch("dryMe.mpesa.stk_push") as push:
            push.return_value = ok_response("ws_A")
            resp = self.cust.post(f"{ORDERS}{per_item.pk}/pay/")
        self.assertEqual(resp.status_code, 200)
        push.assert_called_once_with(phone="0722345678", amount=900, order_id=per_item.pk)

        mixed = self.book([self.kg(), self.each(self.suit, 1)])
        with mock.patch("dryMe.mpesa.stk_push") as push:
            resp = self.cust.post(f"{ORDERS}{mixed.pk}/pay/")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("hasn't weighed", resp.json()["error"])
        push.assert_not_called()

    def test_the_rates_are_copied_onto_the_order(self):
        order = self.book([self.each(self.suit, 1)])
        Service.objects.filter(pk=self.suit.pk).update(price=Decimal("999.00"), name="Renamed")
        line = OrderItem.objects.get(order=order)
        self.assertEqual((line.unit_price, line.service_name, line.line_total), (Decimal("450.00"), "Suit", Decimal("450.00")))

    def test_the_response_lists_the_lines_and_a_one_line_summary(self):
        resp = self.booking([self.kg(), self.each(self.suit, 2)])
        body = resp.json()
        self.assertEqual(body["summary"], "Wash, Suit × 2")
        self.assertEqual(body["price_status"], "estimate")
        self.assertIsNone(body["total_price"])
        wash, suit = body["items"]
        self.assertEqual((wash["service_name"], wash["pricing_type"], wash["load_size"], wash["load_label"]), ("Wash", "per_kg", "medium", "Medium"))
        self.assertIsNone(wash["line_total"])
        self.assertEqual((suit["quantity"], suit["line_total"], suit["category"], suit["category_label"]), (2, "900.00", "dry_cleaning", "Dry cleaning"))

    def test_the_client_cannot_set_the_price_or_state(self):
        order = self.book([self.each(self.suit, 1)], total_price="1", price_status="estimate", weighed_at="2026-01-01T00:00:00Z", status="completed")
        self.assertEqual(order.total_price, Decimal("450.00"))
        self.assertEqual((order.price_status, order.status), ("final", "pending"))
        self.assertIsNone(order.weighed_at)

    def test_the_orders_list_shows_the_lines(self):
        self.book([self.kg(), self.each(self.suit, 2)])
        row = self.cust.get(ORDERS).json()["results"][0]
        self.assertEqual(len(row["items"]), 2)
        self.assertEqual(row["summary"], "Wash, Suit × 2")


# =====================================================================
# what a customer can't send
# =====================================================================
class BookingValidationTests(OrderLinesTestCase):

    def refused(self, items, expect, **extra):
        resp = self.booking(items, **extra)
        self.assertEqual(resp.status_code, 400, (items, resp.content))
        self.assertIn(expect, resp.content.decode(), items)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

    def test_at_least_one_service(self):
        self.refused([], "Choose at least one service.")
        resp = self.cust.post(ORDERS, {"shop_id": self.shop.pk, "customer_phone": "0722", "customer_location": "x"}, format="json")
        self.assertEqual(resp.status_code, 400)                              # no items at all
        old_shape = self.cust.post(ORDERS, {
            "shop_id": self.shop.pk, "service_id": self.wash.pk, "weight": 4,
            "customer_phone": "0722", "customer_location": "x",
        }, format="json")
        self.assertEqual(old_shape.status_code, 400)                         # one service per order is gone

    def test_each_service_can_only_be_on_the_order_once(self):
        self.refused([self.kg(), self.kg(size="large")], "Wash is on the order twice")

    def test_per_item_services_need_a_quantity_and_per_kg_services_need_a_size(self):
        self.refused([{"service_id": self.suit.pk}], "Suit: say how many.")
        self.refused([{"service_id": self.suit.pk, "quantity": 0}], "quantity")
        self.refused([{"service_id": self.suit.pk, "quantity": 101}], "quantity")
        self.refused([{"service_id": self.wash.pk}], "Wash: say roughly how much laundry")
        self.refused([{"service_id": self.wash.pk, "load_size": ""}], "Wash: say roughly how much laundry")
        self.refused([{"service_id": self.wash.pk, "load_size": "huge"}], "load_size")

    def test_services_must_belong_to_the_shop(self):
        other_owner = User.objects.create_user(
            username="owner2", email="owner2@test.com", password="pass12345",
            role="owner", phone="0733345678", location="Nairobi",
        )
        other_shop = Shop.objects.create(owner=other_owner, name="Other", location="CBD", description="x")
        foreign = Service.objects.create(shop=other_shop, name="Foreign", pricing_type="per_kg", price=Decimal("1.00"))
        self.refused([self.kg(), self.kg(foreign)], "Foreign does not belong to this shop")
        self.refused([{"service_id": 999999, "quantity": 1}], "service_id")

    def test_not_an_endless_basket(self):
        many = [
            self.each(Service.objects.create(shop=self.shop, name=f"Item {n}", pricing_type="per_item", price=Decimal("10")), 1)
            for n in range(21)
        ]
        self.refused(many, "up to 20")


# =====================================================================
# categories
# =====================================================================
class CategoryTests(OrderLinesTestCase):

    def test_services_carry_their_category(self):
        rows = {s["name"]: s for s in self.api().get(SERVICES, {"shop": self.shop.pk}).json()}
        self.assertEqual((rows["Suit"]["category"], rows["Suit"]["category_label"]), ("dry_cleaning", "Dry cleaning"))
        self.assertEqual((rows["Wash"]["category"], rows["Wash"]["category_label"]), ("other", "Other"))   # the default

    def test_an_owner_files_a_service_under_a_category(self):
        resp = self.shopkeeper.post(SERVICES, {
            "shop": self.shop.pk, "name": "Duvet", "price": "800", "pricing_type": "per_item", "category": "bedding",
        }, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()["category_label"], "Bedding & bulky items")

        bad = self.shopkeeper.post(SERVICES, {
            "shop": self.shop.pk, "name": "Odd", "price": "1", "pricing_type": "per_item", "category": "magic",
        }, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_an_owner_can_move_a_service_to_another_category(self):
        resp = self.shopkeeper.patch(f"{SERVICES}{self.wash.pk}/", {"category": "wash_fold"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.wash.refresh_from_db()
        self.assertEqual(self.wash.category, "wash_fold")

    def test_a_shops_whole_price_list_comes_back_in_one_list(self):
        for n in range(15):
            Service.objects.create(shop=self.shop, name=f"Extra {n}", pricing_type="per_item", price=Decimal("10"))
        body = self.api().get(SERVICES, {"shop": self.shop.pk}).json()
        self.assertIsInstance(body, list)                                    # not a page of 10
        self.assertEqual(len(body), 18)

    def test_a_service_on_any_line_of_an_order_cannot_be_deleted(self):
        order = self.booking([self.kg(), self.each(self.suit, 1)])
        self.assertEqual(order.status_code, 201)
        resp = self.shopkeeper.delete(f"{SERVICES}{self.suit.pk}/")          # Suit is the SECOND line, not the order's first service
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(Service.objects.filter(pk=self.suit.pk).exists())
        self.assertEqual(self.shopkeeper.delete(f"{SERVICES}{self.shirt.pk}/").status_code, 204)   # unused ones can go


# =====================================================================
# orders from before order lines
# =====================================================================
class OlderOrderTests(OrderLinesTestCase):

    def test_an_older_per_kg_order_is_shown_as_one_line(self):
        order = self.make_order(kg="4.5")                                     # created the old way: a service and a weight
        row = self.cust.get(ORDERS).json()["results"][0]
        self.assertEqual(row["id"], order.pk)
        self.assertEqual(row["summary"], "Wash")
        self.assertEqual(row["items"], [{
            "id": None, "service": self.wash.pk, "service_name": "Wash", "category": "other", "category_label": "Other",
            "pricing_type": "per_kg", "unit_price": "100.00", "quantity": None, "load_size": "", "load_label": "",
            "weight": "4.50", "line_total": "450.00",
        }])
        self.assertEqual(row["price_status"], "final")                        # and it stays payable

    def test_an_older_per_item_order_shows_its_quantity(self):
        order = Order.objects.create(user=self.customer, shop=self.shop, service=self.suit, quantity=3)
        row = self.cust.get(ORDERS).json()["results"][0]
        self.assertEqual(row["id"], order.pk)
        line = row["items"][0]
        self.assertEqual((line["pricing_type"], line["quantity"], line["line_total"]), ("per_item", 3, "1350.00"))
        self.assertEqual(row["summary"], "Suit × 3")

    def test_listing_orders_reads_their_lines_in_one_query(self):
        for _ in range(4):
            self.book([self.kg(), self.each(self.suit, 1)])
        with CaptureQueriesContext(connection) as queries:
            resp = self.cust.get(ORDERS)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["results"]), 4)
        line_queries = [q for q in queries if "dryMe_orderitem" in q["sql"]]
        self.assertEqual(len(line_queries), 1)
