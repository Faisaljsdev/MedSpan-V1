from django import template

from core import matching, reference

register = template.Library()


@register.filter
def price_range(offer):
    if offer.price_min is None and offer.price_max is None:
        return "Price on request"
    lo, hi = offer.price_min, offer.price_max
    if lo is not None and hi is not None and lo > hi:
        return "Price unclear"
    if lo is None:
        text = f"Up to {hi:,} {offer.currency}"
    elif hi is None:
        text = f"From {lo:,} {offer.currency}"
    else:
        text = f"{lo:,}-{hi:,} {offer.currency}" if lo != hi else f"{lo:,} {offer.currency}"
    if offer.currency != "EUR" and offer.currency in reference.EUR_RATES:
        if lo is None:
            text += f" (approx. up to EUR {matching.to_eur(hi, offer.currency):,})"
        elif hi is None:
            text += f" (approx. from EUR {matching.to_eur(lo, offer.currency):,})"
        else:
            text += f" (approx. EUR {matching.to_eur(lo, offer.currency):,}-{matching.to_eur(hi, offer.currency):,})"
    return text


@register.filter
def languages(codes):
    names = reference.language_names(codes)
    return ", ".join(names) if names else "Not listed"


@register.filter
def country(code):
    return reference.country_name(code)


OUTCOME_ICONS = {"pass": "✓", "fail": "✕", "unknown": "?", "partial": "~"}


@register.filter
def outcome_icon(outcome):
    return OUTCOME_ICONS.get(outcome, "")


@register.filter
def warnings(flags):
    return [f for f in flags if f.severity in ("warning", "conflict")]
