"""واجهة دليل الوحدات التنظيمية من SAP — JSON endpoints لمنتقي الوحدات في الشاشات."""
from __future__ import annotations

from django.http import JsonResponse
from django.views import View

from accounts.permissions import Caps, CapabilityRequiredMixin
from core.services import audit
from . import directory
from .client import SapClient


def _jobs_response(request):
    """بحث حي في مسميات SAP الوظيفية مع مطابقة السجل المحلي."""
    from training.models import JobTitle
    try:
        take = int(request.GET.get('take', 50) or 50)
    except (TypeError, ValueError):
        take = 50
    result = SapClient().jobs(
        search=request.GET.get('search', ''),
        page=1, page_size=min(max(take, 1), 200))
    if not result.ok:
        return _error(result.error or 'تعذر الوصول إلى خدمة SAP')
    data = result.data if isinstance(result.data, dict) else {}
    items = data.get('items') or []
    codes = {str(item.get('code') or '').strip() for item in items}
    local = {j.sap_code: j for j in JobTitle.objects.filter(sap_code__in=codes)}
    jobs = []
    for item in items:
        code = str(item.get('code') or '').strip()
        row = local.get(code)
        jobs.append({
            'code': code,
            'title': item.get('title') or '',
            'name': item.get('name') or item.get('title') or '',
            'valid_from': item.get('validFrom') or item.get('valid_from') or '',
            'valid_to': item.get('validTo') or item.get('valid_to') or '',
            'local_id': row.pk if row else None,
            'local_name': row.name if row else '',
        })
    return JsonResponse({'ok': True, 'jobs': jobs, 'total': data.get('total', len(jobs))})


class SapJobsView(CapabilityRequiredMixin, View):
    """بحث لحظي في مسميات الوظائف من SAP API — للعرض فقط بدون حفظ."""

    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS, Caps.ADMIN,
                        Caps.INTEGRATION)

    def get(self, request, *args, **kwargs):
        return _jobs_response(request)


class SapAdoptJobView(CapabilityRequiredMixin, View):
    """حفظ مسمى وظيفي مختار من SAP داخل(JobTitle) مع كود SAP واسم الوحدة."""

    any_capabilities = (Caps.TRAINING_MASTERS, Caps.TRAINING_NEEDS_ENTER,
                        Caps.ADMIN, Caps.INTEGRATION)

    def post(self, request, *args, **kwargs):
        from training.models import JobTitle
        code = str(request.POST.get('code') or '').strip()[:30]
        name = str(request.POST.get('name') or request.POST.get('title') or '').strip()[:160]
        if not code or not name:
            return JsonResponse({'ok': False, 'error': 'كود المسمى واسمها مطلوبان'}, status=400)
        job = JobTitle.objects.filter(sap_code=code).first() or \
            JobTitle.objects.filter(name=name).first()
        if job is None:
            job = JobTitle(sap_code=code, name=name, is_active=True)
            job.save()
            audit(actor=request.user, action='Create', module='training',
                  entity='JobTitle', entity_id=job.pk,
                  details=f'استيراد من SAP: {name} ({code})', request=request)
        else:
            changed = []
            if job.sap_code != code:
                job.sap_code = code
                changed.append('sap_code')
            if job.name != name:
                job.name = name
                changed.append('name')
            if not job.is_active:
                job.is_active = True
                changed.append('is_active')
            if changed:
                job.save(update_fields=changed)
                audit(actor=request.user, action='Update', module='training',
                      entity='JobTitle', entity_id=job.pk,
                      details=f'تحديث من SAP: {name} ({code})', request=request)
        return JsonResponse({'ok': True, 'job': {'id': job.pk, 'code': job.sap_code,
                                                 'name': job.name}})


def _people_response(request):
    """بحث لحظي في موظفي SAP — يغذي منتقي الموظف في شاشات النماذج."""
    try:
        take = int(request.GET.get('take', 20) or 20)
    except (TypeError, ValueError):
        take = 20
    result = SapClient().employees(
        search=request.GET.get('search', ''),
        org_unit_code=request.GET.get('orgUnitCode', ''),
        page=1, page_size=min(max(take, 1), 100))
    if not result.ok:
        return _error(result.error or 'تعذر الوصول إلى خدمة SAP')
    data = result.data if isinstance(result.data, dict) else {}
    people = []
    for item in data.get('items') or []:
        people.append({
            'fileNumber': str(item.get('fileNumber') or item.get('file_number') or ''),
            'fullName': item.get('fullName') or item.get('full_name') or '',
            'jobTitle': item.get('jobTitle') or item.get('job_title') or '',
            'grade': item.get('grade') or '',
            'orgUnitCode': item.get('orgUnitCode') or item.get('org_unit_code') or '',
            'orgUnitName': item.get('orgUnitName') or item.get('org_unit_name') or '',
            'managerName': item.get('managerName') or item.get('manager_name') or '',
            'serviceStatus': item.get('serviceStatus') or item.get('service_status') or '',
        })
    return JsonResponse({'ok': True, 'people': people, 'total': data.get('total', len(people))})


class SapPeopleView(CapabilityRequiredMixin, View):
    """بحث حي في دليل موظفي SAP — للعرض والاختيار فقط بدون حفظ."""

    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
                        Caps.TRAINING_MASTERS, Caps.TRAINING_PLANS,
                        Caps.ADMIN, Caps.INTEGRATION)

    def get(self, request, *args, **kwargs):
        return _people_response(request)


def _error(result_error: str, status: int = 502) -> JsonResponse:
    return JsonResponse({'ok': False, 'error': result_error or 'تعذر الوصول إلى خدمة SAP'},
                        status=status)


class SapDirectoryView(CapabilityRequiredMixin, View):
    """قراءة الدليل: بحث/أبناء/تفاصيل — يتطلب أي قدرة تدريبية أو إدارية."""

    any_capabilities = (Caps.TRAINING_VIEW, Caps.ADMIN, Caps.INTEGRATION)

    def get(self, request, *args, **kwargs):
        action = kwargs.get('action', '')
        if action == 'children':
            rows, error = directory.children_units(request.GET.get('parent', ''))
        elif action == 'tree':
            rows, error = directory.tree_units()
            if error:
                return _error(error)
            return JsonResponse({'ok': True, 'units': rows, 'total': len(rows)})
        elif action == 'units':
            rows, error = directory.search_units(
                request.GET.get('search', ''), request.GET.get('take', 60))
        elif action == 'unit':
            row, error = directory.unit_detail(kwargs.get('code', ''))
            if row is None:
                return _error(error, 404 if 'غير موجودة' in error else 502)
            return JsonResponse({'ok': True, 'unit': row})
        else:
            return JsonResponse({'ok': False, 'error': 'إجراء غير معروف'}, status=404)
        if error:
            return _error(error)
        return JsonResponse({'ok': True, 'units': rows})


class SapAdoptUnitView(CapabilityRequiredMixin, View):
    """حفظ وحدة مختارة من SAP داخل دليل المنظومة المحلي."""

    any_capabilities = (Caps.TRAINING_NEEDS_ENTER, Caps.TRAINING_NEEDS_REVIEW,
                        Caps.TRAINING_MASTERS, Caps.TRAINING_PLANS,
                        Caps.ADMIN, Caps.INTEGRATION)

    def post(self, request, *args, **kwargs):
        row, error = directory.adopt_unit(kwargs.get('code', ''), actor=request.user)
        if row is None:
            return _error(error, 400)
        return JsonResponse({'ok': True, 'unit': row})
