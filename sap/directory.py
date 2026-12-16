"""دليل الوحدات التنظيمية المباشر من SAP — مرآة منطق SapDirectoryService في الدوت نت.

يُحمَّل الهيكل مرة كل بضع دقائق (ذاكرة مؤقتة) ثم تُشتق الأبناء والبحث محليًا،
ويُحفظ في المنظومة المحلية فقط ما يختاره المستخدم عبر adopt.
"""
from __future__ import annotations

import re
import time
from typing import Any

from django.utils import timezone

from accounts.models import Employee, OrgUnit
from .client import SapClient

CACHE_TTL = 300
_cache: dict[str, Any] = {'units': None, 'loaded_at': 0.0}


def _client() -> SapClient:
    return SapClient()


def _fetch_all_units(client: SapClient) -> tuple[list[dict], str]:
    """يسحب كل الوحدات النشطة من SAP (صفحات متعددة عند الحاجة)."""
    units: list[dict] = []
    page = 1
    while True:
        result = client.org_units(page=page, page_size=1000, active=True)
        if not result.ok:
            return units, result.error
        payload = result.data if isinstance(result.data, dict) else {}
        items = payload.get('items') or []
        units.extend(item for item in items if isinstance(item, dict))
        total = payload.get('total') or 0
        if len(items) < 1000 or len(units) >= total:
            return units, ''
        page += 1


def _units() -> tuple[list[dict], str]:
    now = time.monotonic()
    if _cache['units'] is not None and now - _cache['loaded_at'] < CACHE_TTL:
        return _cache['units'], ''
    client = _client()
    units, error = _fetch_all_units(client)
    if error and not units:
        return [], error
    _cache['units'] = units
    _cache['loaded_at'] = now
    return units, ''


def _norm_code(code) -> str:
    """تطبيع كود الوحدة: SAP يعيد parentCode أحيانًا بصفر بادئ (08901775)
    بينما كود الوحدة نفسه بلا صفر (8901775) — المقارنة النصية تفشل فيُعامل
    الابن كجذر. التطبيع بإزالة الأصفار البادئة يوحّد المطابقة."""
    text = str(code or '').strip()
    return text.lstrip('0') or text


def _by_code(units: list[dict]) -> dict[str, dict]:
    return {_norm_code(u.get('code')): u for u in units if u.get('code')}


_ALEF_VARIANTS = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ٱ': 'ا',
                                'ة': 'ه', 'ى': 'ي'})


def _sort_key(unit: dict):
    """ترتيب طبيعي لأبناء الوحدة: مستوى هرمي ثم اسم عربي مقروء —
    توحيد الهمزات والتاء المربوطة والألف المقصورة وتجاهل «ال» التعريف،
    بدل ترتيب الترميز الخام الذي يُظهر الأسماء العربية غير مرتبة."""
    name = str(unit.get('name') or '')
    norm = name.translate(_ALEF_VARIANTS)
    bare = re.sub(r'^ال(?=\S)', '', norm) or norm
    return (unit.get('level') or 0, bare.casefold(), name, str(unit.get('code') or ''))


def _children_map(units: list[dict]) -> dict[str, list[dict]]:
    by_code = _by_code(units)
    children: dict[str, list[dict]] = {}
    roots: list[dict] = []
    for unit in units:
        raw_parent = str(unit.get('parentCode') or '').strip()
        parent = _norm_code(raw_parent)
        if parent and parent in by_code:
            children.setdefault(parent, []).append(unit)
        elif not raw_parent:
            # جذر حقيقي — بلا أب أصلًا. الوحدة ذات الأب المفقود في SAP
            # (parentCode يشير لوحدة محذوفة) لا تُعرض كجذر حتى لا تختلط
            # بالشجرة — تبقى قابلة للاختيار عبر البحث.
            roots.append(unit)
    for key in children:
        children[key].sort(key=_sort_key)
    roots.sort(key=_sort_key)
    children[''] = roots
    return children


def _path_of(code: str, by_code: dict[str, dict],
             cache: dict[str, str] | None = None) -> str:
    key = _norm_code(code)
    if cache is not None and key in cache:
        return cache[key]
    parts = []
    seen = set()
    current = by_code.get(key)
    while current and _norm_code(current.get('code')) not in seen:
        seen.add(_norm_code(current.get('code')))
        parts.append(str(current.get('name') or current.get('code')))
        parent = _norm_code(current.get('parentCode'))
        current = by_code.get(parent)
    path = ' / '.join(reversed(parts))
    if cache is not None:
        cache[key] = path
    return path


def _dto(unit: dict, by_code: dict[str, dict], children: dict[str, list[dict]],
         path_cache: dict[str, str] | None = None) -> dict:
    code = str(unit.get('code') or '')
    return {
        'code': code,
        'name': unit.get('name') or code,
        'parentCode': unit.get('parentCode') or '',
        'path': _path_of(code, by_code, path_cache),
        'level': unit.get('level'),
        'unitType': unit.get('unitType') or '',
        'managerFileNumber': unit.get('managerFileNumber') or '',
        'managerName': unit.get('managerName') or '',
        'employeeCount': unit.get('employeeCount') or 0,
        'childCount': len(children.get(_norm_code(code), [])),
        'isActive': bool(unit.get('isActive', True)),
    }


def search_units(search: str = '', take: int = 60) -> tuple[list[dict], str]:
    units, error = _units()
    if error:
        return [], error
    by_code = _by_code(units)
    children = _children_map(units)
    term = (search or '').strip().lower()
    if term:
        rows = [u for u in units
                if term in str(u.get('name') or '').lower() or term in str(u.get('code') or '').lower()]
        rows = sorted(rows, key=_sort_key)
    else:
        rows = children.get('', [])
    rows = rows[:max(min(int(take or 60), 200), 1)]
    return [_dto(u, by_code, children) for u in rows], ''


def children_units(parent: str = '') -> tuple[list[dict], str]:
    units, error = _units()
    if error:
        return [], error
    by_code = _by_code(units)
    children = _children_map(units)
    parent = _norm_code(parent or '')
    rows = children.get(parent, []) if parent else children.get('', [])
    return [_dto(u, by_code, children) for u in rows], ''


def tree_units() -> tuple[list[dict], str]:
    """الهيكل التنظيمي كاملًا في استجابة واحدة — يغني المنتقي عن التحميل المتسلسل
    مستوى بعد مستوى، فيبني الشجرة والبحث والتابعة محليًا لدى العميل."""
    units, error = _units()
    if error:
        return [], error
    by_code = _by_code(units)
    children = _children_map(units)
    path_cache: dict[str, str] = {}
    rows = [_dto(u, by_code, children, path_cache) for u in units]
    rows.sort(key=_sort_key)
    return rows, ''


def unit_detail(code: str) -> tuple[dict | None, str]:
    code = (code or '').strip()
    units, error = _units()
    by_code = _by_code(units)
    children = _children_map(units)
    unit = by_code.get(_norm_code(code))
    if unit is None and code:
        result = _client().org_unit(code)
        if result.ok and isinstance(result.data, dict):
            unit = result.data
            by_code[_norm_code(code)] = unit
        elif not result.ok:
            return None, result.error
    if unit is None:
        return None, 'الوحدة التنظيمية غير موجودة في SAP'
    return _dto(unit, by_code, children), ''


def adopt_unit(code: str, actor=None, _seen=None) -> tuple[dict | None, str]:
    """يحفظ الوحدة المختارة محليًا (upsert) مع حلّ وحدتها الأصلية إن وُجدت."""
    seen = _seen if _seen is not None else set()
    key = _norm_code(code)
    if key in seen:
        return None, 'تعذر حل التسلسل الهرمي للوحدة (دورة في بيانات SAP).'
    seen = seen | {key}
    detail, error = unit_detail(code)
    if detail is None:
        return None, error or 'تعذر جلب بيانات الوحدة من SAP'
    raw_parent = str(detail.get('parentCode') or '').strip()
    parent_code = raw_parent or _norm_code(detail.get('parentCode'))
    parent = None
    if parent_code:
        # جرّب الكود الخام ثم المطبع — SAP يعيد parentCode أحيانًا بصفر بادئ
        # بينما كود الأب المخزن يحفظ بصيغته الأصلية.
        for candidate in dict.fromkeys([parent_code, _norm_code(parent_code)]):
            parent = OrgUnit.objects.filter(code=candidate).first()
            if parent is not None:
                break
    if parent is None and parent_code:
        adopted, adopt_error = adopt_unit(parent_code, actor, seen)
        if adopted is None and adopt_error:
            return None, adopt_error
        for candidate in dict.fromkeys([parent_code, _norm_code(parent_code)]):
            parent = OrgUnit.objects.filter(code=candidate).first()
            if parent is not None:
                break
    manager_name = detail.get('managerName') or ''
    if not manager_name and detail.get('managerFileNumber'):
        employee = Employee.objects.filter(
            file_number=detail['managerFileNumber']).only('full_name').first()
        manager_name = employee.full_name if employee else ''
    row, _ = OrgUnit.objects.update_or_create(
        code=detail['code'],
        defaults={
            'name': detail['name'],
            'parent': parent,
            'parent_code': parent_code,
            'unit_type': detail.get('unitType') or '',
            'manager_file_number': detail.get('managerFileNumber') or '',
            'manager_name': manager_name,
            'level': detail.get('level'),
            'is_active': detail.get('isActive', True),
            'sap_synced_at': timezone.now(),
        },
    )
    row.path = f'{parent.path or parent.code}/{row.code}' if parent else row.code
    row.save(update_fields=['path'])
    return {
        'id': row.pk, 'code': row.code, 'name': row.name, 'parentCode': row.parent_code,
        'path': row.path, 'level': row.level, 'unitType': row.unit_type,
        'managerFileNumber': row.manager_file_number, 'managerName': row.manager_name,
        'isActive': row.is_active,
    }, ''
