"""Who may change gamification rules and points."""

import inspect

from core.routers import gamification


def test_every_admin_route_requires_an_admin():
    admin = [r for r in gamification.router.routes if "/admin/" in r.path]
    assert len(admin) == 7
    for route in admin:
        if route.path.endswith("/rules"):  # reading the rules is open to everyone
            continue
        assert 'require_admin(current_user' in inspect.getsource(route.endpoint), route.path


def test_no_route_lets_a_caller_post_events():
    paths = {r.path for r in gamification.router.routes}
    assert not [p for p in paths if "/internal/" in p or "/events/" in p]
