"""
Run with:  python manage.py test dryMe.test_migration_order_items -v 2

Migration 0040 gives every existing order a line, files existing services under a category, and drops the
"customer must approve" state. This builds orders the way they exist in the database BEFORE the migration,
runs it, and checks what comes out.
"""
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

BEFORE = [("dryMe", "0039_order_pickup_window")]
AFTER = [("dryMe", "0040_order_items_and_categories")]


class OrdersBecomeLinesTests(TransactionTestCase):

    def setUp(self):
        executor = MigrationExecutor(connection)
        executor.migrate(BEFORE)
        old = executor.loader.project_state(BEFORE).apps

        User, Shop, Service, Order = (old.get_model("dryMe", n) for n in ("User", "Shop", "Service", "Order"))
        owner = User.objects.create(username="o", email="o@x.com", password="x", role="owner", phone="0712345678", location="N")
        customer = User.objects.create(username="c", email="c@x.com", password="x", role="customer", phone="0722345678", location="N")
        shop = Shop.objects.create(owner=owner, name="Suds", location="Kilimani", description="x")
        wash = Service.objects.create(shop=shop, name="Wash", pricing_type="per_kg", price=Decimal("120.00"))
        suit = Service.objects.create(shop=shop, name="Suit", pricing_type="per_item", price=Decimal("450.00"))

        def order(service, **fields):
            return Order.objects.create(user=customer, shop=shop, service=service, **fields).pk

        now = timezone.now()
        self.ids = {
            # booked before weigh-ins existed: the weight and total are simply what they were
            "old_per_kg": order(wash, weight=Decimal("4.50"), total_price=Decimal("540.00"), unit_price=None, price_status="final"),
            # booked with an estimate and not weighed yet: it has no price until the shop weighs it
            "awaiting": order(wash, weight=Decimal("6.00"), total_price=Decimal("720.00"), unit_price=Decimal("120.00"),
                              estimated_weight=Decimal("6.00"), estimated_total_price=Decimal("720.00"), price_status="estimate"),
            # weighed higher than the estimate and waiting for the customer to approve it
            "needs_approval": order(wash, weight=Decimal("6.00"), total_price=Decimal("720.00"), unit_price=Decimal("120.00"),
                                    estimated_weight=Decimal("4.00"), estimated_total_price=Decimal("480.00"),
                                    price_status="needs_approval", weighed_at=now),
            # the shop changed its rate after this order was placed
            "old_rate": order(wash, weight=Decimal("2.00"), total_price=Decimal("200.00"), unit_price=Decimal("100.00"), price_status="final"),
            "per_item": order(suit, quantity=3, total_price=Decimal("1350.00"), price_status="final"),
        }

        executor = MigrationExecutor(connection)
        executor.migrate(AFTER)
        self.new = executor.loader.project_state(AFTER).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def order(self, key):
        return self.new.get_model("dryMe", "Order").objects.get(pk=self.ids[key])

    def line(self, key):
        return self.new.get_model("dryMe", "OrderItem").objects.get(order_id=self.ids[key])

    def test_every_order_has_exactly_one_line(self):
        Order = self.new.get_model("dryMe", "Order")
        OrderItem = self.new.get_model("dryMe", "OrderItem")
        self.assertEqual(Order.objects.count(), 5)
        self.assertEqual(OrderItem.objects.count(), 5)

    def test_services_are_filed_under_a_category(self):
        Service = self.new.get_model("dryMe", "Service")
        self.assertEqual(Service.objects.get(name="Wash").category, "wash_fold")
        self.assertEqual(Service.objects.get(name="Suit").category, "other")

    def test_an_order_booked_before_weigh_ins_keeps_its_weight_and_total(self):
        line, order = self.line("old_per_kg"), self.order("old_per_kg")
        self.assertEqual((line.pricing_type, line.weight, line.line_total), ("per_kg", Decimal("4.50"), Decimal("540.00")))
        self.assertEqual(line.unit_price, Decimal("120.00"))                  # no rate was stored on the order: the service's
        self.assertEqual(line.load_size, "medium")                            # 4.5 kg is nearest to a 4 kg load
        self.assertEqual((order.price_status, order.total_price), ("final", Decimal("540.00")))

    def test_an_order_awaiting_its_weigh_in_has_no_price_yet(self):
        line, order = self.line("awaiting"), self.order("awaiting")
        self.assertEqual((line.weight, line.line_total, line.load_size), (None, None, "large"))
        self.assertEqual((order.price_status, order.total_price), ("estimate", None))

    def test_an_order_waiting_for_approval_becomes_simply_final(self):
        line, order = self.line("needs_approval"), self.order("needs_approval")
        self.assertEqual((line.weight, line.line_total), (Decimal("6.00"), Decimal("720.00")))
        self.assertEqual((order.price_status, order.total_price), ("final", Decimal("720.00")))
        self.assertEqual(line.load_size, "medium")                            # what the customer booked (4 kg), not what it weighed

    def test_the_rate_the_order_was_placed_at_is_kept(self):
        self.assertEqual(self.line("old_rate").unit_price, Decimal("100.00"))   # not the service's current KES 120

    def test_a_per_item_order_keeps_its_quantity_and_total(self):
        line = self.line("per_item")
        self.assertEqual((line.pricing_type, line.quantity, line.line_total, line.unit_price), ("per_item", 3, Decimal("1350.00"), Decimal("450.00")))
        self.assertEqual(line.load_size, "")
