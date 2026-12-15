from django.urls import path

from accounts import views as accounts

urlpatterns = [
    path("api/auth/register/", accounts.register),
    path("api/auth/login/", accounts.login),
    path("api/auth/me/", accounts.me),
    path("api/providers/", accounts.ProviderList.as_view()),
]
