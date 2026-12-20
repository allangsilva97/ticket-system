"""Regression tests for bugs found while auditing the API: explicit nulls, password edge cases,
agent visibility, pagination bounds, the dashboard trend and e-mail robustness."""
import re
from datetime import datetime, time, timedelta
from unittest import mock

from test_api import ApiTestCase, PASSWORD  # sets up the temporary database first

from config import settings
from database import SessionLocal, utcnow
from models import Ticket
from services import email_service, sla_service


class ExplicitNullTests(ApiTestCase):
    """PUT bodies treat "omitted" as "keep". An explicit null used to reach the database: it either failed
    with a 400/500 or stored a NULL that made every later read of the row fail with a 500."""

    def assert_everything_still_readable(self):
        self.assertEqual(self.client.get("/api/auth/users", headers=self.admin).status_code, 200)
        self.assertEqual(self.client.get("/api/companies", headers=self.admin).status_code, 200)
        self.login("client@a.example.com")

    def test_self_update_rejects_null_language(self):
        for field in ("language", "full_name", "email"):
            r = self.client.put("/api/auth/me", json={field: None}, headers=self.client_a)
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")
        self.assertEqual(self.client.get("/api/auth/me", headers=self.client_a).status_code, 200)
        self.assert_everything_still_readable()

    def test_admin_user_update_rejects_null_on_required_fields(self):
        url = f"/api/auth/users/{self.client_id}"
        for field in ("email", "full_name", "role", "language", "is_active"):
            r = self.client.put(url, json={field: None}, headers=self.admin)
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")
        self.assert_everything_still_readable()

    def test_admin_user_update_still_allows_removing_the_company(self):
        r = self.client.put(f"/api/auth/users/{self.client_id}", json={"company_id": None}, headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["company_id"])

    def test_company_update_rejects_null_on_required_fields(self):
        url = f"/api/companies/{self.company_a}"
        for field in ("name", "sla_hours", "is_active"):
            r = self.client.put(url, json={field: None}, headers=self.admin)
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")
        self.assertEqual(self.client.get(url, headers=self.admin).status_code, 200)
        self.assert_everything_still_readable()

    def test_company_update_still_allows_clearing_optional_fields(self):
        url = f"/api/companies/{self.company_a}"
        self.client.put(url, json={"phone": "123", "city": "Recife"}, headers=self.admin)
        r = self.client.put(url, json={"phone": None, "city": None}, headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["phone"])

    def test_ticket_update_rejects_null_on_required_fields(self):
        url = f"/api/tickets/{self.create_ticket(self.client_a, self.company_a)['id']}"
        for field in ("title", "priority", "category"):
            r = self.client.put(url, json={field: None}, headers=self.admin)
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")

    def test_ticket_update_still_allows_clearing_description_and_assignee(self):
        ticket = self.create_ticket(self.client_a, self.company_a)
        url = f"/api/tickets/{ticket['id']}"
        self.client.put(f"{url}/assign", json={"assignee_id": self.agent_id}, headers=self.admin)
        r = self.client.put(url, json={"description": None, "assignee_id": None}, headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["description"])
        self.assertIsNone(r.json()["assignee_id"])

    def test_comment_update_rejects_null(self):
        ticket = self.create_ticket(self.client_a, self.company_a)
        base = f"/api/tickets/{ticket['id']}/comments"
        comment = self.client.post(base, json={"content": "hello"}, headers=self.admin).json()
        for field in ("content", "is_internal"):
            r = self.client.put(f"/api/tickets/comments/{comment['id']}", json={field: None}, headers=self.admin)
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")
        # A stored NULL in is_internal used to make the whole comment list answer 500
        self.assertEqual(self.client.get(base, headers=self.admin).status_code, 200)


class PasswordEdgeCaseTests(ApiTestCase):
    """passlib refuses NUL bytes and passwords over 4096 characters; that is a wrong password (or a
    validation error), never a server error."""

    def test_login_with_unhashable_password_is_a_plain_401(self):
        for password in ("secret\x00pass", "x" * 5000):
            r = self.client.post("/api/auth/login", data={"username": "admin@example.com", "password": password})
            self.assertEqual(r.status_code, 401, r.text)

    def test_nul_in_a_new_password_is_a_validation_error(self):
        r = self.client.post("/api/auth/register", headers=self.admin, json={
            "email": "nul@example.com", "password": "abcdefg\x00h", "full_name": "Nul", "role": "client"})
        self.assertEqual(r.status_code, 422, r.text)
        r = self.client.put("/api/auth/me/password", headers=self.client_a, json={
            "current_password": PASSWORD, "new_password": "abcdefg\x00h"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_wrong_current_password_with_nul_is_a_400_not_a_500(self):
        r = self.client.put("/api/auth/me/password", headers=self.client_a, json={
            "current_password": "bad\x00password", "new_password": "AnotherPass123!"})
        self.assertEqual(r.status_code, 400, r.text)


class AgentTicketVisibilityTests(ApiTestCase):
    """GET /api/users/{id}/tickets must not show more than GET /api/tickets/{id} allows."""

    def setUp(self):
        super().setUp()
        self.other_agent_id = self.create_user("agent2@a.example.com", "agent", self.company_a)

    def test_agent_does_not_see_other_company_tickets_assigned_to_a_colleague(self):
        secret = self.create_ticket(self.admin, self.company_b)
        self.client.put(f"/api/tickets/{secret['id']}/assign", json={"assignee_id": self.other_agent_id},
                        headers=self.admin)
        self.assertEqual(self.client.get(f"/api/tickets/{secret['id']}", headers=self.agent).status_code, 403)

        r = self.client.get(f"/api/users/{self.other_agent_id}/tickets", headers=self.agent)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(secret["id"], [t["id"] for t in r.json()])

    def test_agent_keeps_seeing_what_is_assigned_to_them_and_their_company(self):
        foreign = self.create_ticket(self.admin, self.company_b)
        self.client.put(f"/api/tickets/{foreign['id']}/assign", json={"assignee_id": self.agent_id}, headers=self.admin)
        own = self.create_ticket(self.client_a, self.company_a)
        self.client.put(f"/api/tickets/{own['id']}/assign", json={"assignee_id": self.other_agent_id},
                        headers=self.admin)

        mine = [t["id"] for t in self.client.get(f"/api/users/{self.agent_id}/tickets", headers=self.agent).json()]
        self.assertEqual(mine, [foreign["id"]])  # assigned to them, although from another company
        colleague = self.client.get(f"/api/users/{self.other_agent_id}/tickets", headers=self.agent).json()
        self.assertEqual([t["id"] for t in colleague], [own["id"]])  # same company

    def test_admin_sees_everything(self):
        secret = self.create_ticket(self.admin, self.company_b)
        self.client.put(f"/api/tickets/{secret['id']}/assign", json={"assignee_id": self.other_agent_id},
                        headers=self.admin)
        r = self.client.get(f"/api/users/{self.other_agent_id}/tickets", headers=self.admin)
        self.assertEqual([t["id"] for t in r.json()], [secret["id"]])


class PaginationBoundsTests(ApiTestCase):
    def test_admin_user_list_rejects_negative_offset_and_limit(self):
        for query in ("skip=-1", "limit=0", "limit=-1"):
            r = self.client.get(f"/api/auth/users?{query}", headers=self.admin)
            self.assertEqual(r.status_code, 422, f"{query}: {r.text}")

    def test_admin_user_list_still_paginates(self):
        r = self.client.get("/api/auth/users?limit=1", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()), 1)
        r = self.client.get("/api/auth/users?skip=1000", headers=self.admin)
        self.assertEqual(r.json(), [])


class TrendTests(ApiTestCase):
    def test_oldest_day_of_the_trend_counts_the_whole_day(self):
        days = 7
        ticket = self.create_ticket(self.client_a, self.company_a)
        first_day = utcnow().date() - timedelta(days=days)
        db = SessionLocal()
        try:
            # One second after midnight on the oldest day shown: earlier than "now minus 7 days" for any hour
            db.get(Ticket, ticket["id"]).created_at = datetime.combine(first_day, time(0, 0, 1))
            db.commit()
        finally:
            db.close()

        data = self.client.get(f"/api/dashboard/charts/tickets-by-date?days={days}", headers=self.admin).json()["data"]
        self.assertEqual(len(data), days + 1)
        self.assertEqual(data[0], {"date": first_day.isoformat(), "count": 1})


class EmailRobustnessTests(ApiTestCase):
    def _smtp_send(self, mail):
        """Run email_service.send against a mocked SMTP server; returns (result, message handed to the server)."""
        with mock.patch.object(settings, "SMTP_HOST", "smtp.example.com"), mock.patch("smtplib.SMTP") as smtp:
            result = email_service.send(mail)
            server = smtp.return_value.__enter__.return_value
            sent = server.send_message.call_args.args[0] if server.send_message.called else None
        return result, sent

    def test_line_breaks_in_the_subject_do_not_break_sending_or_inject_headers(self):
        mail = email_service.Email(["x@example.com"], "Broken\nTitle\r\nBcc: evil@example.com", "<p>hi</p>")
        result, sent = self._smtp_send(mail)
        self.assertTrue(result)
        self.assertEqual(sent["Subject"], "Broken Title Bcc: evil@example.com")
        self.assertIsNone(sent["Bcc"])

    def test_sla_check_survives_a_ticket_title_with_line_breaks(self):
        ticket = self.client.post("/api/tickets", headers=self.client_a, json={
            "title": "Printer\nbroken", "company_id": self.company_a}).json()
        self.client.put(f"/api/tickets/{ticket['id']}/assign", json={"assignee_id": self.agent_id}, headers=self.admin)
        db = SessionLocal()
        try:
            db.get(Ticket, ticket["id"]).sla_due_at = utcnow() - timedelta(hours=1)
            db.commit()
        finally:
            db.close()

        with mock.patch.object(settings, "SMTP_HOST", "smtp.example.com"), mock.patch("smtplib.SMTP") as smtp:
            db = SessionLocal()
            try:
                self.assertEqual(sla_service.run_sla_check(db), {"warnings": 0, "breaches": 1})
            finally:
                db.close()
            self.assertTrue(smtp.return_value.__enter__.return_value.send_message.called)

    def test_ticket_link_opens_the_management_panel(self):
        html = email_service._layout("Title", "<p>body</p>", ticket_id=42)
        self.assertIn(f"{settings.APP_URL.rstrip('/')}/painel#ticket-42", html)
        self.assertNotIn("/#ticket-", html)


class AdminPanelPageTests(ApiTestCase):
    def test_chart_library_is_pinned_with_an_integrity_hash(self):
        html = self.client.get("/painel").text
        tag = re.search(r"<script[^>]*cdn\.jsdelivr\.net/npm/chart\.js@\d[\d.]*/[^>]*>", html, re.S)
        self.assertIsNotNone(tag, "Chart.js must be pinned to an exact version")
        self.assertIn('integrity="sha384-', tag.group(0))
        self.assertIn('crossorigin="anonymous"', tag.group(0))
