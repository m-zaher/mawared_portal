import base64
import secrets
import time
import uuid

from django.conf import settings
from django.utils.deprecation import MiddlewareMixin

from .services import audit

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'nonce-{nonce}'; "
    "font-src 'self'; "
    "script-src 'self' 'nonce-{nonce}'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)
PERMISSIONS_POLICY = 'camera=(), microphone=(), geolocation=(), payment=(), usb=()'
SKIP_PREFIXES = ('/static/', '/media/', '/favicon.ico', '/health/')


class SecurityHeadersMiddleware:
    """يفرض سياسات المتصفح على واجهات البوابة فقط؛ لوحة إدارة جانغو تحتاج استثناءها."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = base64.b64encode(secrets.token_bytes(16)).decode('ascii')
        response = self.get_response(request)
        # صفحات خطأ جانجو التقنية (DEBUG) تعتمد على CSS/JS داخلي بلا nonce — استثناؤها من الـ CSP
        debug_error_page = settings.DEBUG and response.status_code >= 400
        if not request.path.startswith('/admin/') and not debug_error_page:
            policy = CONTENT_SECURITY_POLICY.format(nonce=request.csp_nonce)
            if request.is_secure():
                policy += "; upgrade-insecure-requests"
            response.headers.setdefault('Content-Security-Policy', policy)
        response.headers.setdefault('Permissions-Policy', PERMISSIONS_POLICY)
        response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
        response.headers.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        if request.user.is_authenticated:
            response.headers.setdefault('Cache-Control', 'no-store, private')
        return response


class RequestContextMiddleware:
    """يعطي كل طلب معرّفًا موحدًا يظهر في سجل التدقيق ورسائل الأخطاء."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.request_id = request.META.get('HTTP_X_REQUEST_ID') or uuid.uuid4().hex
        response = self.get_response(request)
        response.headers['X-Request-ID'] = request.request_id
        return response


class AuditMiddleware(MiddlewareMixin):
    """يسجل كل وصول ناجح أو مرفوض لمستخدم مسجل، مع المدة ورمز الاستجابة."""

    def process_request(self, request):
        request._audit_started = time.monotonic()

    def process_response(self, request, response):
        user = getattr(request, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return response
        if request.path.startswith(SKIP_PREFIXES):
            return response
        if request.method == 'OPTIONS':
            return response
        duration = int((time.monotonic() - getattr(request, '_audit_started', time.monotonic())) * 1000)
        severity = 'warning' if response.status_code >= 400 else 'info'
        try:
            audit(
                actor=user,
                action='Access',
                module=(request.resolver_match.app_name if request.resolver_match else ''),
                entity=(request.resolver_match.url_name if request.resolver_match else ''),
                details=f'{request.method} {request.path}',
                request=request,
                severity=severity,
                status_code=response.status_code,
                duration_ms=duration,
            )
        except Exception:  # لا يجوز أن يُسقط فشل التسجيل الطلب نفسه
            pass
        return response
