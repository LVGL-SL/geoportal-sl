"""User-Agent parsing without the unmaintained django-user-agents integration.

The ``user-agents`` library preserves the API this project actually uses:
``request.user_agent.browser.family`` and ``request.user_agent.is_mobile``.
"""

from user_agents import parse


class UserAgentMiddleware:
    """Attach a parsed user agent to each incoming Django request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.user_agent = parse(request.META.get("HTTP_USER_AGENT", ""))
        return self.get_response(request)
