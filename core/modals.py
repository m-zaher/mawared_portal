"""دعم النماذج المنبثقة (?modal=1) — مشترك بين كل الوحدات.

القالب الكامل يعمل كصفحة مستقلة، وعند طلب ?modal=1 يعيد الجزء فقط
ليُحقن في نافذة app.js، ويرد {ok, redirect} عند الحفظ الناجح."""
from django.http import JsonResponse
from django.shortcuts import redirect

from .services import safe_internal_url


def is_modal_request(request) -> bool:
    return request.GET.get('modal') == '1'


def modal_next(request) -> str:
    return (request.GET.get('next') or request.POST.get('next') or '').strip()


def modal_target(request, fallback: str) -> str:
    """وجهة العودة بعد النجاح: الصفحة الأصلية إن كانت آمنة وإلا الصفحة الافتراضية."""
    target = modal_next(request)
    return target if safe_internal_url(target) else fallback


def modal_done(request, fallback: str):
    """نتيجة موحّدة لنهاية نماذج النوافذ: JSON داخل النافذة وتوجيه عادي خارجها."""
    url = modal_target(request, fallback)
    if is_modal_request(request):
        return JsonResponse({'ok': True, 'redirect': url})
    return redirect(url)


class ModalFormMixin:
    """يفتح نموذج Create/Update كجزء HTML داخل النافذة المنبثقة (?modal=1)
    ويعيد {ok, redirect} عند الحفظ — نفس نمط ResourceCreateView.
    يوضع أولًا في قواعد الصف حتى يسبق CreateView/UpdateView في MRO."""

    fragment_template = ''

    def dispatch(self, request, *args, **kwargs):
        if is_modal_request(request) and self.fragment_template:
            self.template_name = self.fragment_template
        return super().dispatch(request, *args, **kwargs)

    def modal_response(self, request, response):
        """للنماذج التي تعيد توجيهًا مخصصًا: JSON عند modal وإلا الرد الأصلي."""
        if is_modal_request(request):
            return JsonResponse({'ok': True, 'redirect': modal_target(request, response.url)})
        return response

    def form_valid(self, form):
        response = super().form_valid(form)
        return self.modal_response(self.request, response)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault('modal', is_modal_request(self.request))
        context.setdefault('modal_next', modal_next(self.request))
        context.setdefault('locked_names', [])
        return context
