from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from ledger import onboarding, payments, views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", views.home, name="home"),
    path("signup/", onboarding.signup, name="signup"),
    path("purchase/", onboarding.purchase, name="purchase"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("demo/", views.start_demo, name="demo"),
    path("upload/", views.upload),
    path("imports/", views.history),
    path("imports/<int:pk>/", views.job),
    path("billing/<int:pk>/", views.checkout_status),
    path("bills/<int:pk>/", views.details),
    path("chat/", views.chat),
    path("chat/voice/", views.transcribe),
    path("samples/<str:kind>/", views.sample),
    path("bills/<int:pk>/pdf/", views.bill_pdf),
    path("bills/<int:pk>/update/", views.update),
    path("reports/<int:year>/<str:kind>/", views.report),
    path("reports/<int:year>/<str:kind>/csv/", views.report, {"csv": True}),
    path("checkout/<int:plan_id>/", payments.checkout),
    path("pay/<int:pk>/", payments.pay, name="pay"),
    path("razorpay/webhook/", payments.webhook, name="razorpay_webhook"),
]
