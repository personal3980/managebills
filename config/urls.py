from django.contrib import admin
from django.urls import path
from django.views.generic import TemplateView

from ledger import captcha, onboarding, payments, verification, views

urlpatterns = [
    path("privacy/", TemplateView.as_view(template_name="privacy.html"), name="privacy"),
    path("terms/", TemplateView.as_view(template_name="terms.html"), name="terms"),
    path("admin/", admin.site.urls),
    path("", views.home, name="home"),
    path("verify-email/", verification.verify, name="verify-email"),
    path("captcha/<str:action>/audio/", captcha.audio, name="captcha-audio"),
    path("captcha/<str:action>/refresh/", captcha.refresh, name="captcha-refresh"),
    path("signup/", onboarding.signup, name="signup"),
    path("purchase/", onboarding.purchase, name="purchase"),
    path("login/", views.SignInView.as_view(), name="login"),
    path("logout/", views.sign_out, name="logout"),
    path("logout", views.sign_out),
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
