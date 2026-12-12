from decimal import Decimal

from django import template
from django.contrib.humanize.templatetags.humanize import intcomma

register = template.Library()


@register.simple_tag(takes_context=True)
def money(context, amount) -> str:
    """Format an amount with the studio currency symbol, e.g. ``GH₵ 1,000.00``."""
    site = context.get("site")
    symbol = site.currency_symbol if site is not None else ""
    value = Decimal(amount or 0).quantize(Decimal("0.01"))
    return f"{symbol} {intcomma(value)}".strip()
