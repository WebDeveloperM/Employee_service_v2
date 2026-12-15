from django import template

from ..latin import to_latin as _to_latin

register = template.Library()


@register.filter
def to_latin(value):
    """{{ employee.first_name|to_latin }} — кириллчадан янги лотин алифбосига автоматик ўгирилгани (employees/latin.py)."""
    return _to_latin(value)
