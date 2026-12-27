import re
import time
from datetime import timedelta

import pytest
from sqlalchemy import update

ORIGIN = {'Origin': 'http://127.0.0.1:8000'}
PASSWORD = 'correct horse battery staple'


@pytest.fixture
async def admin(db, admin_principal_factory):
    principal = admin_principal_factory(username='admin-auth')
    db.add(principal)
    await db.commit()
    return principal


async def _login(http, username='admin-auth', password='wrong password', **headers):
    return await http.post('/api/admin/login', json={'username': username, 'password': password}, headers={**ORIGIN, **headers})


async def test_sixth_failed_login_is_limited_even_with_the_right_password(http, admin):
    for _ in range(5):
        assert (await _login(http)).status_code == 401
    response = await _login(http, password=PASSWORD)
    assert response.status_code == 429
    assert response.json()['error']['code'] == 'LOGIN_RATE_LIMITED'
    assert 0 < int(response.headers['Retry-After']) <= 900


async def test_success_resets_the_count_and_the_window_expires(http, db, admin, monkeypatch):
    from app.models import LoginThrottle
    from app.services import auth

    # Username limit only; failures from one address are kept after a success on purpose.
    monkeypatch.setattr(auth, 'client_ip', lambda *_: None)

    for _ in range(4):
        await _login(http)
    assert (await _login(http, password=PASSWORD)).status_code == 200
    http.cookies.clear()
    for _ in range(5):
        assert (await _login(http)).status_code == 401
    assert (await _login(http, password=PASSWORD)).status_code == 429
    await db.execute(update(LoginThrottle).values(window_started_at=LoginThrottle.window_started_at - timedelta(minutes=16)))
    await db.commit()
    assert (await _login(http, password=PASSWORD)).status_code == 200


async def test_a_known_device_is_not_locked_out_by_someone_else(http, admin):
    assert (await _login(http, password=PASSWORD)).status_code == 200
    device = dict(http.cookies)
    http.cookies.clear()
    for _ in range(6):
        await _login(http)
    assert (await _login(http, password=PASSWORD)).status_code == 429
    http.cookies.update(device)
    assert (await _login(http, password=PASSWORD)).status_code == 200


async def test_a_device_cookie_only_counts_for_its_own_username(http, db, admin, admin_principal_factory):
    db.add(admin_principal_factory(username='editor-auth', role='editor'))
    await db.commit()
    assert (await _login(http, username='editor-auth', password=PASSWORD)).status_code == 200
    for _ in range(5):
        await _login(http)
    assert (await _login(http)).status_code == 429


async def test_ip_limit_uses_only_the_configured_header(http, admin, settings, monkeypatch):
    monkeypatch.setattr(settings, 'client_ip_header', 'cf-connecting-ip')
    for i in range(5):
        # A spoofed X-Forwarded-For must not open a fresh bucket.
        assert (await _login(http, username=f'nobody-{i}', **{'CF-Connecting-IP': '203.0.113.7', 'X-Forwarded-For': f'198.51.100.{i}'})).status_code == 401
    assert (await _login(http, username='nobody-9', **{'CF-Connecting-IP': '203.0.113.7'})).status_code == 429
    assert (await _login(http, username='nobody-9', **{'CF-Connecting-IP': '203.0.113.8'})).status_code == 401


def test_client_ip_is_ignored_when_it_would_be_the_proxy(settings, monkeypatch):
    from starlette.requests import Request

    from app.services.auth import client_ip

    def request(headers=()):
        return Request({'type': 'http', 'client': ('10.0.0.1', 1), 'headers': [(k.encode(), v.encode()) for k, v in headers]})

    monkeypatch.setattr(settings, 'client_ip_header', '')
    monkeypatch.setattr(settings, 'environment', 'production')
    assert client_ip(request(), settings) is None
    monkeypatch.setattr(settings, 'client_ip_header', 'cf-connecting-ip')
    assert client_ip(request([('cf-connecting-ip', 'not an address')]), settings) is None
    assert client_ip(request([('cf-connecting-ip', '2001:db8:1:2:3:4:5:6')]), settings) == '2001:db8:1:2::/64'


async def test_unknown_username_costs_as_much_as_a_wrong_password(http, admin):
    async def timed(username):
        started = time.perf_counter()
        assert (await _login(http, username=username)).status_code == 401
        return time.perf_counter() - started

    known = min([await timed('admin-auth') for _ in range(3)])
    unknown = min([await timed(f'nobody-{i}') for i in range(2)])
    assert unknown > known * 0.5


@pytest.mark.parametrize(
    'referer,allowed',
    [
        ('http://127.0.0.1:8000/admin/articles', True),
        ('http://127.0.0.1:8000', True),
        ('http://127.0.0.1:8000.evil.com/', False),
        ('http://127.0.0.1:8000@evil.com/', False),
        ('http://127.0.0.1:80001/', False),
        ('https://127.0.0.1:8000/', False),
        ('http://[broken', False),
        ('', False),
    ],
)
async def test_referer_must_match_an_allowed_origin_exactly(http, admin, referer, allowed):
    token = (await _login(http, password=PASSWORD)).json()['data']['csrfToken']
    response = await http.get('/api/admin/articles', headers={'X-CSRF-Token': token, 'Referer': referer})
    assert response.status_code == (200 if allowed else 403)


async def test_security_headers(http, tmp_path, monkeypatch):
    from app import main

    (tmp_path / 'index.html').write_text('<div id="root"></div>')
    monkeypatch.setattr(main, 'ADMIN_DIST', tmp_path)
    http._transport.app = main.create_app()
    for path in ('/admin/', '/healthz', '/api/admin/session', '/missing'):
        headers = (await http.get(path)).headers
        assert headers['X-Frame-Options'] == 'DENY', path
        assert headers['X-Content-Type-Options'] == 'nosniff', path
        assert headers['Referrer-Policy'] == 'same-origin', path
        assert 'camera=()' in headers['Permissions-Policy'], path
        assert "frame-ancestors 'none'" in headers['Content-Security-Policy'], path
    admin_policy = (await http.get('/admin/')).headers['Content-Security-Policy']
    assert re.search(r"script-src 'self'(;|$)", admin_policy)
    assert 'unsafe' not in admin_policy
    assert 'https://res.cloudinary.com' in admin_policy
