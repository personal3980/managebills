import re

from django.urls import reverse

from .base import LedgerCase


class TermsTests(LedgerCase):
    def test_terms_are_public_and_read_only(self):
        url = reverse("terms")
        self.assertEqual(url, "/terms/")
        page = self.client.get(url)
        self.assertContains(page, "Terms &amp; Conditions")
        self.assertContains(page, "indirect, incidental, special or consequential losses")
        self.assertContains(page, "statutory refund and dispute rights")
        self.assertContains(page, 'href="mailto:')
        self.assertContains(page, 'href="tel:+91')
        self.assertContains(page, 'href="/privacy/"')
        self.assertEqual(self.client.head(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 405)
        for anchor in re.findall(r'href="#([^"]+)"', page.content.decode()):
            self.assertContains(page, f'id="{anchor}"', count=1)

    def test_terms_are_visible_before_signup_and_in_the_workspace(self):
        for url in ("/login/", "/signup/", "/privacy/"):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), 'href="/terms/"')
        self.client.force_login(self.user)
        page = self.client.get("/")
        self.assertContains(page, 'href="/terms/"')
        self.assertContains(page, 'href="/terms/#payments"')
