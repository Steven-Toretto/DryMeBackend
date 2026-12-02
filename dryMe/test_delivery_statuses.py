"""
Run with:  python manage.py test dryMe.test_delivery_statuses -v 2

picked_up -> washing -> completed -> out_for_delivery -> delivered, set by the shop for now.
"""
from decimal import Decimal

from .models import Notification, Review, Wallet
from .services import payments
from .test_wallet import stk_payload
from .test_weigh_in import ORDERS, WeighInTestCase


class DeliveryStatusTests(WeighInTestCase):

    def status(self, order):
        order.refresh_from_db()
        return order.status

    # ---- the happy path ----
    def test_the_whole_journey_with_timestamps_and_notifications(self):
        order = self.confirmed(4)
        self.assertEqual(self.weigh(order, 4.5).status_code, 200)
        order.refresh_from_db()
        self.mark_paid(order)                                  # KES 450

        for new in ("picked_up", "washing", "completed", "out_for_delivery", "delivered"):
            self.assertEqual(self.set_status(order, new).status_code, 200, new)
            self.assertEqual(self.status(order), new)

        order.refresh_from_db()
        for field in ("picked_up_at", "washing_at", "completed_at", "out_for_delivery_at", "delivered_at"):
            self.assertIsNotNone(getattr(order, field), field)

        kinds = set(Notification.objects.filter(user=self.customer).values_list("notif_type", flat=True))
        self.assertTrue({"order_picked_up", "order_delivering", "order_delivered"} <= kinds)
        self.assertEqual(Wallet.objects.get(owner=self.owner).balance, Decimal("405.00"))   # credited once, at completion

    def test_the_api_exposes_the_new_timestamps(self):
        order = self.confirmed(4)
        self.set_status(order, "picked_up")
        row = self.cust.get(ORDERS).json()["results"][0]
        self.assertIsNotNone(row["picked_up_at"])
        self.assertIsNone(row["delivered_at"])

    # ---- picking up ----
    def test_only_an_accepted_order_can_be_picked_up(self):
        pending = self.book(4)
        resp = self.set_status(pending, "picked_up")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Accept the order", resp.json()["error"])

    def test_the_laundry_can_still_be_weighed_after_pickup(self):
        order = self.confirmed(4)
        self.set_status(order, "picked_up")
        self.assertEqual(self.weigh(order, 4.5).status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.total_price, Decimal("450.00"))

    def test_washing_still_waits_for_the_weigh_in_and_payment_after_pickup(self):
        order = self.confirmed(4)
        self.set_status(order, "picked_up")
        resp = self.set_status(order, "washing")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Weigh the laundry first", resp.json()["error"])

    def test_no_going_back_once_picked_up(self):
        order = self.confirmed(4)
        self.set_status(order, "picked_up")
        for back in ("pending", "confirmed", "picked_up"):
            self.assertEqual(self.set_status(order, back).status_code, 400, back)
        self.assertEqual(self.status(order), "picked_up")

    def test_the_customer_can_no_longer_cancel_and_the_shop_can_no_longer_decline(self):
        order = self.confirmed(4)
        self.set_status(order, "picked_up")
        self.assertEqual(self.cust.post(f"{ORDERS}{order.pk}/cancel/").status_code, 400)
        self.assertEqual(self.shopkeeper.post(f"{ORDERS}{order.pk}/decline/", {"reason": "Sorry"}, format="json").status_code, 400)
        self.assertEqual(self.status(order), "picked_up")

    # ---- sending it back ----
    def test_delivery_steps_must_come_after_washing(self):
        order = self.book_per_item()
        self.set_status(order, "confirmed")
        self.set_status(order, "washing")
        self.assertEqual(self.set_status(order, "out_for_delivery").status_code, 400)
        self.assertEqual(self.set_status(order, "delivered").status_code, 400)
        self.assertEqual(self.status(order), "washing")

    def test_a_washed_order_can_be_delivered_directly_or_via_out_for_delivery(self):
        direct = self.book_per_item()
        for new in ("confirmed", "washing", "completed", "delivered"):
            self.assertEqual(self.set_status(direct, new).status_code, 200, new)

        routed = self.book_per_item()
        for new in ("confirmed", "washing", "completed", "out_for_delivery", "delivered"):
            self.assertEqual(self.set_status(routed, new).status_code, 200, new)

    def test_a_washed_or_dispatched_order_cannot_be_rewound_and_a_delivered_one_is_final(self):
        order = self.book_per_item()
        for new in ("confirmed", "washing", "completed"):
            self.set_status(order, new)
        for back in ("pending", "washing", "completed"):
            self.assertEqual(self.set_status(order, back).status_code, 400, back)

        self.set_status(order, "out_for_delivery")
        self.assertEqual(self.set_status(order, "washing").status_code, 400)

        self.set_status(order, "delivered")
        for any_status in ("pending", "completed", "out_for_delivery", "delivered"):
            self.assertEqual(self.set_status(order, any_status).status_code, 400, any_status)

    # ---- money ----
    def test_a_payment_that_lands_after_delivery_still_credits_the_shop(self):
        order = self.book_per_item(quantity=2, price="150.00")     # KES 300, payable before or after
        for new in ("confirmed", "washing", "completed", "out_for_delivery", "delivered"):
            self.set_status(order, new)
        self.assertFalse(Wallet.objects.filter(owner=self.owner).exists())

        self.assertEqual(self.pay(order)[0].status_code, 200)
        payments.process_stk_callback(stk_payload("ws_CO_W", amount=300, receipt="RCPT_LATE"))

        self.assertEqual(Wallet.objects.get(owner=self.owner).balance, Decimal("270.00"))   # 300 less 10%
        self.assertLedgerBalanced()

    # ---- after delivery ----
    def test_a_delivered_order_can_be_reviewed_and_archived(self):
        order = self.book_per_item()
        for new in ("confirmed", "washing", "completed", "delivered"):
            self.set_status(order, new)

        review = self.cust.post(f"{ORDERS}{order.pk}/review/", {"rating": 5, "comment": "Great"}, format="json")
        self.assertEqual(review.status_code, 201)
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(self.cust.put(f"{ORDERS}{order.pk}/archive/").status_code, 200)

    def test_an_order_still_being_washed_cannot_be_reviewed(self):
        order = self.book_per_item()
        self.set_status(order, "confirmed")
        self.set_status(order, "washing")
        resp = self.cust.post(f"{ORDERS}{order.pk}/review/", {"rating": 5}, format="json")
        self.assertEqual(resp.status_code, 400)