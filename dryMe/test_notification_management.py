"""
Run with:  python manage.py test dryMe.test_notification_management -v 2

Deleting notifications: one, the read ones, or all. Always only the signed-in user's own.
"""
from rest_framework.test import APIClient

from .models import Notification
from .test_wallet import WalletTestCase

LIST = "/api/notifications/"
CLEAR = "/api/notifications/clear/"


class NotificationManagementTests(WalletTestCase):

    def setUp(self):
        super().setUp()
        self.client_owner = APIClient()
        self.client_owner.force_authenticate(self.owner)

    def note(self, user=None, read=False, kind="order_confirmed"):
        return Notification.objects.create(user=user or self.owner, notif_type=kind, message="hello", is_read=read)

    # ---- one ----
    def test_delete_one_removes_only_that_notification_and_reports_unread(self):
        keep = self.note()
        gone = self.note()
        resp = self.client_owner.delete(f"{LIST}{gone.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"deleted": 1, "unread_count": 1})
        self.assertEqual(list(Notification.objects.values_list("pk", flat=True)), [keep.pk])

    def test_nobody_can_delete_someone_elses_notification(self):
        theirs = self.note(user=self.customer)
        resp = self.client_owner.delete(f"{LIST}{theirs.pk}/")
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(Notification.objects.filter(pk=theirs.pk).exists())

    def test_deleting_one_that_is_already_gone_is_a_404(self):
        self.assertEqual(self.client_owner.delete(f"{LIST}999999/").status_code, 404)

    # ---- many ----
    def test_delete_read_keeps_the_unread_ones(self):
        self.note(read=True)
        self.note(read=True)
        unread = self.note(read=False)
        resp = self.client_owner.delete(f"{CLEAR}?scope=read")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"deleted": 2, "unread_count": 1})
        self.assertEqual(list(Notification.objects.values_list("pk", flat=True)), [unread.pk])

    def test_read_is_the_default_scope(self):
        self.note(read=True)
        self.note(read=False)
        self.assertEqual(self.client_owner.delete(CLEAR).json()["deleted"], 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_delete_all_clears_everything_of_mine_and_nothing_of_anyone_elses(self):
        self.note(read=True)
        self.note(read=False)
        other = self.note(user=self.customer)
        resp = self.client_owner.delete(f"{CLEAR}?scope=all")
        self.assertEqual(resp.json(), {"deleted": 2, "unread_count": 0})
        self.assertEqual(list(Notification.objects.values_list("pk", flat=True)), [other.pk])

    def test_an_unknown_scope_is_refused_and_deletes_nothing(self):
        self.note()
        resp = self.client_owner.delete(f"{CLEAR}?scope=everything")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Notification.objects.count(), 1)

    # ---- marking read ----
    def test_mark_one_read_reports_the_new_unread_count(self):
        first = self.note()
        self.note()
        resp = self.client_owner.patch(f"{LIST}{first.pk}/read/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["unread_count"], 1)
        first.refresh_from_db()
        self.assertTrue(first.is_read)

    def test_cannot_mark_someone_elses_read(self):
        theirs = self.note(user=self.customer)
        self.assertEqual(self.client_owner.patch(f"{LIST}{theirs.pk}/read/").status_code, 404)

    def test_mark_all_read_still_works(self):
        self.note()
        self.note()
        self.assertEqual(self.client_owner.put(f"{LIST}mark-read/").status_code, 200)
        self.assertEqual(Notification.objects.filter(is_read=False).count(), 0)

    # ---- who may call ----
    def test_anonymous_gets_401(self):
        anon = APIClient()
        self.assertEqual(anon.delete(CLEAR).status_code, 401)
        self.assertEqual(anon.delete(f"{LIST}1/").status_code, 401)
        