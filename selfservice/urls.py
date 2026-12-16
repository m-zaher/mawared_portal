from django.urls import path

from core.views import ServiceDirectoryView

from . import views

app_name = 'selfservice'

urlpatterns = [
    path('', views.MyRequestsView.as_view(), name='my_requests'),
    path('services/', ServiceDirectoryView.as_view(), name='services'),
    path('announcements/', views.AnnouncementsView.as_view(), name='announcements'),
    path('new/', views.RequestCreateView.as_view(), name='create'),
    path('queue/', views.ApprovalQueueView.as_view(), name='queue'),
    path('types/', views.RequestTypeListView.as_view(), name='types'),
    path('types/new/', views.RequestTypeCreateView.as_view(), name='type_create'),
    path('types/<int:pk>/edit/', views.RequestTypeUpdateView.as_view(), name='type_edit'),
    path('<int:pk>/', views.RequestDetailView.as_view(), name='detail'),
    path('<int:pk>/pdf/', views.RequestPdfView.as_view(), name='pdf'),
    path('<int:pk>/edit/', views.RequestUpdateView.as_view(), name='edit'),
    path('<int:pk>/submit/', views.SubmitRequestView.as_view(), name='submit'),
    path('<int:pk>/decide/', views.DecideRequestView.as_view(), name='decide'),
    path('<int:pk>/withdraw/', views.WithdrawRequestView.as_view(), name='withdraw'),
    path('<int:pk>/close/', views.CloseRequestView.as_view(), name='close'),
]
