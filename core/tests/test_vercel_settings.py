"""Deployment settings are checked in fresh processes without database access."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

import pytest


def load_settings(overrides):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("DJANGO_", "VERCEL")) and k != "DATABASE_URL"}
    env["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(64)
    env.update(overrides)
    return subprocess.run([sys.executable, "-c", """
import json
from config import settings as s
d = s.DATABASES['default']
print(json.dumps(dict(debug=s.DEBUG, hosts=s.ALLOWED_HOSTS, origins=s.CSRF_TRUSTED_ORIGINS,
    engine=d['ENGINE'], max_age=d['CONN_MAX_AGE'], options=d.get('OPTIONS', {}),
    cursors_disabled=d.get('DISABLE_SERVER_SIDE_CURSORS', False),
    secure=getattr(s, 'SESSION_COOKIE_SECURE', False),
    redirect=getattr(s, 'SECURE_SSL_REDIRECT', False), storage=s.STORAGES['staticfiles']['BACKEND'])))
"""], cwd=Path(__file__).resolve().parents[2], env=env, capture_output=True, text=True)


@pytest.fixture
def cloud_env():
    return {"VERCEL": "1", "VERCEL_ENV": "preview",
            "VERCEL_URL": "medspan-preview.example.com",
            "VERCEL_BRANCH_URL": "medspan-branch.example.com",
            "VERCEL_PROJECT_PRODUCTION_URL": "medspan.example.com",
            "DJANGO_SECRET_KEY": secrets.token_urlsafe(64),
            "DATABASE_URL": "postgresql://localhost/medspan_settings_test"}


def test_vercel_defaults_are_secure_and_pooler_compatible(cloud_env):
    result = load_settings(cloud_env)
    assert result.returncode == 0, "Settings import failed; diagnostics suppressed to protect environment values"
    settings = json.loads(result.stdout)
    assert settings['debug'] is False
    assert settings['secure'] is settings['redirect'] is True
    assert settings['max_age'] == 0 and settings['cursors_disabled'] is True
    assert settings['options']['sslmode'] == 'require'
    assert settings['engine'] == 'django.db.backends.postgresql'
    assert settings['hosts'] == ['medspan-preview.example.com', 'medspan-branch.example.com', 'medspan.example.com']
    assert settings['origins'] == ['https://' + host for host in settings['hosts']]
    assert 'CompressedManifest' in settings['storage']


@pytest.mark.parametrize('change, expected', [
    ({'DJANGO_SECRET_KEY': ''}, 'DJANGO_SECRET_KEY'),
    ({'DJANGO_SECRET_KEY': 'test-only-short-value'}, 'DJANGO_SECRET_KEY'),
    ({'DATABASE_URL': ''}, 'DATABASE_URL'),
    ({'DATABASE_URL': 'sqlite:///:memory:'}, 'PostgreSQL'),
    ({'DJANGO_DEBUG': '1'}, 'DJANGO_DEBUG'),
    ({'DJANGO_ALLOWED_HOSTS': '*'}, 'exact'),
    ({'DJANGO_CSRF_TRUSTED_ORIGINS': 'https://*.vercel.app'}, 'exact'),
])
def test_vercel_rejects_unsafe_configuration(cloud_env, change, expected):
    result = load_settings({**cloud_env, **change})
    assert result.returncode != 0
    assert expected in result.stderr


def test_explicit_custom_domain_is_preserved(cloud_env):
    result = load_settings({**cloud_env, 'DJANGO_ALLOWED_HOSTS': ' demo.example.org ',
                            'DJANGO_CSRF_TRUSTED_ORIGINS': ' https://demo.example.org '})
    assert result.returncode == 0
    settings = json.loads(result.stdout)
    assert 'demo.example.org' in settings['hosts']
    assert 'https://demo.example.org' in settings['origins']


@pytest.mark.parametrize('env', [{}, {'VERCEL': '1', 'VERCEL_ENV': 'development'}])
def test_local_sqlite_development_still_works(env):
    result = load_settings(env)
    assert result.returncode == 0
    settings = json.loads(result.stdout)
    assert settings['debug'] is True
    assert settings['engine'] == 'django.db.backends.sqlite3'


def test_vercel_can_serialize_admin_settings_before_django_setup():
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("DJANGO_", "VERCEL")) and k != "DATABASE_URL"}
    env["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(64)
    env['DJANGO_SETTINGS_MODULE'] = 'config.settings'
    result = subprocess.run([sys.executable, '-c', """
import json
import django
from django.conf import settings
json.dumps(settings.UNFOLD, default=str)
django.setup()
from django.urls import resolve
for group in settings.UNFOLD['SIDEBAR']['navigation']:
    for item in group['items']:
        link = item['link']
        url = str(link(None) if callable(link) else link)
        assert resolve(url).url_name
print('ok')
"""], cwd=Path(__file__).resolve().parents[2], env=env, capture_output=True, text=True)
    assert result.returncode == 0, 'Admin settings serialization or navigation resolution failed'
    assert result.stdout.strip() == 'ok'
