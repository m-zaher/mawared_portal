from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('core.urls')),
    path('', include('accounts.urls')),
    path('training/', include('training.urls')),
    path('requests/', include('selfservice.urls')),
    path('tasks/', include('workflow.urls')),
    path('integration/sap/', include('sap.urls')),
]

if settings.DEBUG:
    # في التطوير تُخدم الوسائط عبر المسار المحلي؛ في الإنتاج يكفي
    # core:protected_media الذي يتطلب تسجيل الدخول.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
