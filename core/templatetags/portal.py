from django import template
from django.contrib.staticfiles.storage import staticfiles_storage
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()


@register.simple_tag
def icon(name: str) -> str:
    """يرسم أيقونة من ملف الرموز الموحد دون أي أنماط مضمّنة."""
    href = f'{staticfiles_storage.url("icons.svg")}#i-{escape(name)}'
    return mark_safe(
        '<app-icon aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><use href="{href}"></use></svg></app-icon>'
    )


@register.simple_tag(takes_context=True)
def url_replace(context, **kwargs) -> str:
    query = context['request'].GET.copy()
    for key, value in kwargs.items():
        query[key] = value
    return query.urlencode()
