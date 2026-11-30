from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("search/", views.search, name="search"),
    path("needs/<uuid:reference_id>/", views.results, name="results"),
    path("needs/<uuid:reference_id>/offers/<int:offer_id>/", views.offer_detail, name="offer_detail"),
    path("enquiries/<uuid:reference_id>/", views.enquiry_status, name="enquiry_status"),
    path("account/signup/", views.signup, name="signup"),
    path("account/login/", views.PatientLoginView.as_view(), name="login"),
    path("account/logout/", LogoutView.as_view(), name="logout"),
    path("account/", views.portal, name="portal"),
]
