"""Capture annotated screenshots for the user guide.

Run with the dev server up on 127.0.0.1:8000 and fresh demo data:
    .venv/bin/python manage.py seed_demo
    .venv/bin/python docs/capture_screenshots.py

Numbered callouts are drawn on the page before each screenshot; the guide
explains each number.
"""

import os
import secrets
import sys
from pathlib import Path

import django

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # ORM lookups alongside Playwright's sync API
django.setup()

from playwright.sync_api import sync_playwright  # noqa: E402

from core.models import CapacityOffer, Enquiry, Provider  # noqa: E402

BASE = "http://127.0.0.1:8000"
OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)

CALLOUT_JS = """
(items) => {
  document.querySelectorAll('.guide-callout').forEach(e => e.remove());
  items.forEach(([selector, n]) => {
    const el = document.querySelector(selector);
    if (!el) { console.warn('callout target missing', selector); return; }
    const r = el.getBoundingClientRect();
    const sx = window.scrollX, sy = window.scrollY;
    const box = document.createElement('div');
    box.className = 'guide-callout';
    Object.assign(box.style, {position: 'absolute', left: (r.left + sx - 4) + 'px', top: (r.top + sy - 4) + 'px',
      width: (r.width + 8) + 'px', height: (r.height + 8) + 'px', border: '2.5px solid #e11d48',
      borderRadius: '10px', zIndex: 9998, pointerEvents: 'none'});
    const badge = document.createElement('div');
    badge.className = 'guide-callout';
    badge.textContent = n;
    Object.assign(badge.style, {position: 'absolute', left: (r.left + sx - 16) + 'px', top: (r.top + sy - 16) + 'px',
      width: '28px', height: '28px', borderRadius: '50%', background: '#e11d48', color: '#fff',
      font: '700 15px/28px Inter, sans-serif', textAlign: 'center', zIndex: 9999, pointerEvents: 'none',
      boxShadow: '0 2px 6px rgba(0,0,0,.3)'});
    document.body.appendChild(box); document.body.appendChild(badge);
  });
}
"""


def shot(page, name, callouts=(), full=False, wait=600, clip=None):
    page.wait_for_timeout(wait)
    # Settle animations so nothing is captured mid-fade.
    page.add_style_tag(content="*{animation-delay:0s!important;animation-duration:.01s!important;transition:none!important}"
                               ".reveal{opacity:1!important;transform:none!important}"
                               ".toasts{display:none!important}"
                               ".site-header{position:static!important}#submit-row{position:relative!important}")
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(150)
    if callouts:
        page.evaluate(CALLOUT_JS, [list(c) for c in callouts])
    if clip:
        r = page.evaluate("(sel) => { const b = document.querySelector(sel).getBoundingClientRect();"
                          " return {x: b.left + scrollX, y: b.top + scrollY, w: b.width, h: b.height}; }", clip)
        pad = 28
        page.screenshot(path=str(OUT / f"{name}.png"), full_page=True,
                        clip={"x": max(r["x"] - pad, 0), "y": max(r["y"] - pad, 0),
                              "width": r["w"] + 2 * pad, "height": r["h"] + 2 * pad})
    else:
        page.screenshot(path=str(OUT / f"{name}.png"), full_page=full)
    print("saved", name)


def console_login(page, username, password):
    page.goto(f"{BASE}/admin/login/")
    page.fill("#id_username", username)
    page.fill("#id_password", password)
    page.click("button[type=submit]")
    page.wait_for_url(f"{BASE}/admin/")


def main():
    provider_a = Provider.objects.get(short_label="Provider A")
    oliver_a = Enquiry.objects.get(patient__username="oliver@example.org", offer__provider=provider_a)
    amelia_a = Enquiry.objects.get(patient__username="amelia@example.org", offer__provider=provider_a)
    knee_a = CapacityOffer.objects.get(provider=provider_a, procedure__code="knee-total-arthroplasty")
    sierra = Provider.objects.get(name="Hospital Sierra Clara")

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1280, "height": 860}, device_scale_factor=1.5,
                                  locale="en-GB")
        page = ctx.new_page()

        # --- Patient journey (anonymous) -------------------------------------
        page.goto(BASE + "/")
        shot(page, "01-home", [(".hero-actions .btn-primary", 1), (".hero-visual", 2), (".nav", 3)])

        page.goto(BASE + "/search/")
        page.select_option("#id_home_country", "GB")
        page.check("input[name=required_capabilities][value=anticoagulated]")
        page.check("input[name=languages][value=en]")
        page.fill("#id_budget_eur", "13000")
        shot(page, "02-search", [("fieldset:nth-of-type(1)", 1), ("fieldset:nth-of-type(2)", 2),
                                 ("fieldset:nth-of-type(3)", 3)], full=True)

        # Hold the results request so the skeleton can be captured.
        held = []
        page.route("**/needs/*/?partial=1", lambda route: held.append(route))
        page.click("button[type=submit]")
        page.wait_for_selector(".skeleton-card")
        page.wait_for_timeout(900)
        page.screenshot(path=str(OUT / "03-loading.png"))
        print("saved 03-loading")
        held[0].continue_()
        page.unroute("**/needs/*/?partial=1")
        page.wait_for_selector(".results-summary", timeout=15000)
        results_url = page.url
        page.set_viewport_size({"width": 1280, "height": 1080})
        shot(page, "04-results", [(".results-summary", 1), (".result .fit", 2), (".result .checks", 3)])
        page.set_viewport_size({"width": 1280, "height": 860})
        shot(page, "04b-results-verify", [(".bucket-verify .callout-verify", 4), (".bucket-verify .flags", 5)],
             clip=".bucket-verify")

        page.click(".bucket-potential .result-head h3 a")
        page.wait_for_selector(".verdict")
        offer_url = page.url
        shot(page, "05-offer-detail", [(".verdict", 1), (".rules", 2), (".flag-list, .card:nth-child(3) p", 3),
                                       (".enquiry-box", 4)], full=True)

        # --- Accounts -----------------------------------------------------------
        page.goto(f"{BASE}/account/signup/?next={offer_url.replace(BASE, '')}")
        page.fill("#id_full_name", "Demo Patient")
        page.fill("#id_email", "demo.patient@example.org")
        signup_value = secrets.token_urlsafe(24)
        page.fill("#id_password1", signup_value)
        page.fill("#id_password2", signup_value)
        shot(page, "06-signup", [(".auth-card", 1), (".pw-toggle", 2)])

        page.goto(BASE + "/account/login/")
        shot(page, "07-login", [(".auth-card form", 1), (".auth-switch.muted", 2)])

        page.fill("#id_username", "amelia@example.org")
        page.fill("#id_password", os.environ["MEDSPAN_PATIENT_PASSWORD"])
        page.click("button[type=submit]")
        page.wait_for_url(BASE + "/account/")
        shot(page, "08-portal", [(".nav-portal", 1), (".stat-grid", 2), (".request.has-update", 3),
                                 (".request.has-update .mini-progress", 4)], full=True)

        page.goto(BASE + amelia_a.get_absolute_url())
        shot(page, "09-status", [(".update-banner", 1), (".progress", 2), (".reply", 3), (".timeline", 4)], full=True)

        page.goto(offer_url)
        shot(page, "10-request-form", [(".enquiry-box", 1)])
        ctx.clear_cookies()

        # --- Provider console -------------------------------------------------------
        console_login(page, "providera", os.environ["MEDSPAN_PROVIDER_PASSWORD"])
        shot(page, "11-provider-dashboard", [(".ms-kpis", 1), (".ms-todos", 2), (".ms-ring-wrap", 3),
                                             (".ms-dash > section.ms-card .ms-table", 4)], full=True)

        page.goto(f"{BASE}/admin/core/enquiry/{oliver_a.pk}/change/")
        page.fill("#id_provider_reply", "Thank you, Oliver. Most patients fly home 10 to 14 days after surgery.")
        shot(page, "12-provider-reply", [("#id_status", 1), ("#id_provider_reply", 2)], full=False)

        page.goto(f"{BASE}/admin/core/capacityoffer/{knee_a.pk}/change/")
        shot(page, "13-provider-offer", [("#id_slots_available", 1), ("#id_capabilities", 2)], full=True)
        ctx.clear_cookies()

        # --- MedSpan staff console -------------------------------------------------
        console_login(page, "admin", os.environ["MEDSPAN_ADMIN_PASSWORD"])
        shot(page, "14-admin-dashboard", [(".ms-kpis", 1), (".ms-grid .ms-card:first-child", 2), (".ms-bars", 3),
                                          (".ms-feed", 4)], full=True)
        page.goto(f"{BASE}/admin/core/provider/{sierra.pk}/change/")
        shot(page, "15-admin-verify", [("#id_profile_verified_at", 1), ("#accreditations-group", 2)], full=True)

        browser.close()


if __name__ == "__main__":
    main()
