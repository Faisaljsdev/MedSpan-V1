"""Unit tests for the matching engine. No database needed."""

from datetime import date, timedelta

import pytest

from core import matching as m

TODAY = date(2026, 11, 1)


def offer(**overrides):
    base = dict(
        offer_id=1,
        provider_name="Test Hospital",
        procedure_code="knee",
        country="PT",
        latitude=41.15,
        longitude=-8.61,
        languages=("pt", "en"),
        capabilities={"anticoagulated": True, "high_bmi": False},
        price_min=9000,
        price_max=11000,
        slots_available=5,
        earliest_date=TODAY + timedelta(days=20),
        availability_updated_at=TODAY - timedelta(days=2),
        profile_verified_at=TODAY - timedelta(days=10),
        accreditations=(m.AccreditationFact("JCI", "verified", TODAY + timedelta(days=300)),),
    )
    base.update(overrides)
    return m.OfferFacts(**base)


def need(**overrides):
    base = dict(procedure_code="knee", home_country="GB")
    base.update(overrides)
    return m.Need(**base)


def check(result, criterion):
    return next(c for c in result.checks if c.criterion == criterion)


def test_clean_offer_is_potential_match_without_flags():
    r = m.evaluate(need(home_country="PT", languages=("en",), budget_eur=12000), offer(), TODAY)
    assert r.bucket == m.POTENTIAL
    assert r.flags == []
    assert r.score == 100


def test_other_procedure_is_excluded():
    r = m.evaluate(need(procedure_code="hip"), offer(), TODAY)
    assert r.bucket == m.EXCLUDED


def test_paused_offer_is_excluded():
    r = m.evaluate(need(), offer(active=False), TODAY)
    assert r.bucket == m.EXCLUDED
    assert "paused" in r.blocking_reasons[0]


def test_declared_false_capability_excludes():
    r = m.evaluate(need(required_capabilities=("high_bmi",)), offer(), TODAY)
    assert r.bucket == m.EXCLUDED


def test_missing_capability_needs_verification_not_match():
    r = m.evaluate(need(required_capabilities=("revision_surgery",)), offer(), TODAY)
    assert r.bucket == m.VERIFY
    assert r.open_questions


def test_unknown_slots_need_verification_and_zero_slots_exclude():
    assert m.evaluate(need(), offer(slots_available=None), TODAY).bucket == m.VERIFY
    assert m.evaluate(need(), offer(slots_available=0), TODAY).bucket == m.EXCLUDED


def test_deadline_before_earliest_date_excludes():
    r = m.evaluate(need(needed_by=TODAY + timedelta(days=10)), offer(), TODAY)
    assert r.bucket == m.EXCLUDED


def test_travel_limit_excludes_far_provider():
    r = m.evaluate(need(max_travel_km=500), offer(), TODAY)
    assert r.bucket == m.EXCLUDED
    assert check(r, "Travel distance").outcome == m.FAIL


def test_strict_budget_with_unknown_price_needs_verification():
    r = m.evaluate(need(budget_eur=10000, budget_is_hard=True),
                   offer(price_min=None, price_max=None), TODAY)
    assert r.bucket == m.VERIFY


def test_soft_budget_never_excludes():
    r = m.evaluate(need(budget_eur=1000), offer(), TODAY)
    assert r.bucket == m.POTENTIAL
    assert check(r, "Price").points == 0


def test_unknown_data_earns_no_points_but_counts_in_total():
    known = m.evaluate(need(languages=("en",)), offer(), TODAY)
    unknown = m.evaluate(need(languages=("en",)), offer(languages=None), TODAY)
    assert unknown.possible_points == known.possible_points
    assert check(unknown, "Language").points == 0
    assert unknown.score < known.score


def test_unexpressed_preferences_are_not_scored():
    r = m.evaluate(need(), offer(), TODAY)
    criteria = {c.criterion for c in r.preference_checks}
    assert "Price" not in criteria and "Language" not in criteria


def test_past_earliest_date_is_conflict_and_treated_as_unknown():
    r = m.evaluate(need(), offer(earliest_date=TODAY - timedelta(days=5)), TODAY)
    assert any(f.severity == "conflict" for f in r.flags)
    assert check(r, "Waiting time").outcome == m.UNKNOWN


def test_inverted_price_range_is_conflict():
    r = m.evaluate(need(budget_eur=20000), offer(price_min=15000, price_max=9000), TODAY)
    assert any("inconsistent" in f.text for f in r.flags)
    assert check(r, "Price").outcome == m.UNKNOWN


def test_stale_availability_and_unverified_accreditation_are_flagged():
    r = m.evaluate(
        need(),
        offer(availability_updated_at=TODAY - timedelta(days=45),
              accreditations=(m.AccreditationFact("JCI", "self_reported"),)),
        TODAY,
    )
    texts = " ".join(f.text for f in r.flags)
    assert "45 days ago" in texts
    assert "self-reported" in texts
    assert check(r, "Accreditation").points == m.PARTIAL_ACCREDITATION_POINTS


def test_verified_but_expired_accreditation_is_conflict_and_scores_zero():
    r = m.evaluate(
        need(),
        offer(accreditations=(m.AccreditationFact("JCI", "verified", TODAY - timedelta(days=1)),)),
        TODAY,
    )
    assert any(f.severity == "conflict" for f in r.flags)
    assert check(r, "Accreditation").points == 0


def test_foreign_currency_is_converted():
    r = m.evaluate(need(budget_eur=8000), offer(price_min=26000, price_max=32000, currency="PLN"), TODAY)
    assert "€5,980" in check(r, "Price").detail


def test_ordering_puts_potential_before_verify_before_excluded():
    results = m.match(
        need(),
        [offer(offer_id=1, slots_available=0), offer(offer_id=2, slots_available=None), offer(offer_id=3)],
        TODAY,
    )
    assert [r.offer.offer_id for r in results] == [3, 2, 1]


@pytest.mark.parametrize("value,expected", [(0, 1.0), (30, 1.0), (75, 0.5), (120, 0.0), (500, 0.0)])
def test_scaled(value, expected):
    assert m._scaled(value, 30, 120) == pytest.approx(expected)
