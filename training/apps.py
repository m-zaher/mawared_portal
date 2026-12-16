from django.apps import AppConfig
from django.db.models.signals import post_delete, post_save


class TrainingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'training'
    verbose_name = 'موديول التدريب'

    def ready(self):
        # أسماء المستخدمين تُخزَّن مؤقتًا في needs._user_display — نمسح الكاش
        # عند أي إنشاء/تعديل/حذف حتى لا تبقى أسماء قديمة في شاشات الحصر.
        from accounts.models import User
        from .views.needs import _user_display

        def _clear_display_cache(**kwargs):
            _user_display.cache_clear()

        for signal, label in ((post_save, 'save'), (post_delete, 'delete')):
            signal.connect(_clear_display_cache, sender=User,
                           dispatch_uid=f'user-display-cache-{label}')
