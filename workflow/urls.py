from django.urls import path

from . import views

app_name = 'workflow'

urlpatterns = [
    path('', views.MyTasksView.as_view(), name='my_tasks'),
    path('queue/', views.TaskQueueView.as_view(), name='queue'),
    path('<int:pk>/complete/', views.CompleteTaskView.as_view(), name='complete'),
    path('<int:pk>/claim/', views.ClaimTaskView.as_view(), name='claim'),
    path('<int:pk>/release/', views.ReleaseTaskView.as_view(), name='release'),
    path('<int:pk>/reassign/', views.ReassignTaskView.as_view(), name='reassign'),
    path('<int:pk>/cancel/', views.CancelTaskView.as_view(), name='cancel'),
]
