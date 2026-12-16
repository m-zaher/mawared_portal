from django.urls import path

from . import views

app_name = 'sap'

urlpatterns = [
    path('directory/org-units/children/', views.SapDirectoryView.as_view(),
         {'action': 'children'}, name='directory_children'),
    path('directory/org-units/tree/', views.SapDirectoryView.as_view(),
         {'action': 'tree'}, name='directory_tree'),
    path('directory/org-units/', views.SapDirectoryView.as_view(),
         {'action': 'units'}, name='directory_units'),
    path('directory/org-units/<str:code>/', views.SapDirectoryView.as_view(),
         {'action': 'unit'}, name='directory_unit'),
    path('directory/org-units/<str:code>/adopt/', views.SapAdoptUnitView.as_view(),
         name='directory_adopt'),
    path('directory/jobs/', views.SapJobsView.as_view(), name='directory_jobs'),
    path('directory/employees/', views.SapPeopleView.as_view(), name='directory_people'),
    path('directory/jobs/adopt/', views.SapAdoptJobView.as_view(), name='directory_job_adopt'),
]
