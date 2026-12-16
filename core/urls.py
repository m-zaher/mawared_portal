from django.urls import path
from django.views.generic import RedirectView

from . import views

app_name = 'core'

urlpatterns = [
    path('media/<path:path>', views.ProtectedMediaView.as_view(), name='protected_media'),
    path('', views.HomeView.as_view(), name='home'),
    path('health/', views.health, name='health'),
    path('notifications/', views.NotificationListView.as_view(), name='notifications'),
    path('notifications/feed/', views.NotificationFeedView.as_view(), name='notification_feed'),
    path('notifications/read-all/', views.NotificationReadAllView.as_view(), name='notifications_read_all'),
    path('notifications/archive-stale/', views.NotificationArchiveStaleView.as_view(),
         name='notifications_archive_stale'),
    path('notifications/<int:pk>/read/', views.NotificationReadView.as_view(), name='notification_read'),
    path('notifications/<int:pk>/archive/', views.NotificationArchiveView.as_view(),
         name='notification_archive'),
    path('notifications/<int:pk>/restore/', views.NotificationRestoreView.as_view(),
         name='notification_restore'),
    path('profile/', views.ProfileView.as_view(), name='profile'),
    path('apps/', views.AppsCenterView.as_view(), name='apps'),
    path('admin-portal/', views.AppsCenterView.as_view(), name='admin_portal'),
    path('apps/hr/', RedirectView.as_view(pattern_name='selfservice:my_requests', permanent=True)),
    path('apps/approvals/', RedirectView.as_view(pattern_name='workflow:my_tasks', permanent=True)),
    path('apps/training/', RedirectView.as_view(pattern_name='training:dashboard', permanent=True)),
    path('apps/<slug:code>/', views.AppComingView.as_view(), name='app_coming'),
    path('system-admin/', views.SystemHomeView.as_view(), name='system_home'),
    path('system-admin/settings/', views.SettingsView.as_view(), name='settings'),
    path('system-admin/reference/', views.ReferenceListView.as_view(), name='reference'),
    path('system-admin/geography/', views.GeographyView.as_view(), name='geography'),
    path('system-admin/notification-templates/', views.NotificationTemplateListView.as_view(), name='notification_templates'),
    path('system-admin/notifications/dispatch/', views.NotificationDispatchView.as_view(),
         name='notification_dispatch'),
    path('system-admin/notifications/<int:pk>/retry/', views.NotificationRetryView.as_view(),
         name='notification_retry'),
    path('system-admin/integration/', views.IntegrationView.as_view(), name='integration'),
    path('integration/sap/', RedirectView.as_view(pattern_name='core:integration', permanent=True)),
    path('geography/', RedirectView.as_view(pattern_name='core:geography', permanent=True)),
    path('audit/', views.AuditListView.as_view(), name='audit'),
]
