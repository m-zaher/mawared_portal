from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.LoginView.as_view(), name='login'),
    path('logout/', views.LogoutView.as_view(), name='logout'),
    path('password/', views.PortalPasswordChangeView.as_view(), name='password'),
    path('manage/', views.AdminHubView.as_view(), name='hub'),
    path('users/', views.UserListView.as_view(), name='users'),
    path('users/new/', views.UserCreateView.as_view(), name='user_create'),
    path('users/<int:pk>/', views.UserUpdateView.as_view(), name='user_edit'),
    path('roles/', views.RoleListView.as_view(), name='roles'),
    path('roles/new/', views.RoleCreateView.as_view(), name='role_create'),
    path('roles/<int:pk>/', views.RoleUpdateView.as_view(), name='role_edit'),
]
