from decimal import Decimal
from django import template

register = template.Library()


@register.filter
def money(value):
    value = Decimal(value or 0)
    integer, fraction = format(abs(value), '.2f').split('.')
    parts = [integer[-3:]]
    integer = integer[:-3]
    while integer:
        parts.insert(0, integer[-2:])
        integer = integer[:-2]
    return ('−' if value < 0 else '') + '₹' + ','.join(parts) + ('.' + fraction if fraction != '00' else '')
