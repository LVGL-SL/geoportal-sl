"""Focused regression checks for Django 5.2 migration changes.

Run with pytest (see docs/DJANGO52_MIGRATION.md).
"""
from django.test import RequestFactory, SimpleTestCase

from Geoportal.middleware import UserAgentMiddleware
from searchCatalogue.views import get_data


class UpgradeCompatibilityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_user_agent_middleware_preserves_browser_interface(self):
        request = self.factory.get(
            "/", HTTP_USER_AGENT=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )
        middleware = UserAgentMiddleware(lambda req: req.user_agent.browser.family)
        self.assertEqual(middleware(request), "Chrome")
        self.assertFalse(request.user_agent.is_mobile)

    def test_non_ajax_data_requests_return_empty_response(self):
        request = self.factory.post("/search/get_data/", data={})
        response = get_data(request)
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {"html": "", "url": ""})

    def test_ajax_header_is_accessible_via_request_headers(self):
        request = self.factory.post(
            "/search/get_data/", HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(request.headers.get("x-requested-with"), "XMLHttpRequest")
