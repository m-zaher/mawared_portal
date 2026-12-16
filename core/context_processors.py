from pathlib import Path

from django.conf import settings


def _static_version():
    # بدون cache: runserver لا يعيد التحميل عند تعديل ملفات static،
    # فيجب حساب الإصدار مع كل طلب حتى يتغير ‎?v=‎ ويجلب المتصفح الملف الجديد.
    latest = 0
    for path in Path(settings.BASE_DIR, 'static').rglob('*'):
        if path.suffix in {'.css', '.js'} and path.is_file():
            latest = max(latest, int(path.stat().st_mtime))
    return latest


def static_assets(request):
    return {'static_version': _static_version()}
