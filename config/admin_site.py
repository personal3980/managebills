from django_otp.admin import OTPAdminAuthenticationForm, OTPAdminSite

from ledger.captcha import CaptchaForm


class AdminLogin(CaptchaForm, OTPAdminAuthenticationForm):
    captcha_action = "admin_login"

    def clean_otp(self, user):
        # Most staff have one authenticator. Let django-otp validate it and enforce throttling.
        if user and not self.cleaned_data.get("otp_device"):
            choices = self.device_choices(user)
            if len(choices) == 1:
                self.cleaned_data["otp_device"] = choices[0][0]
        try:
            return super().clean_otp(user)
        finally:
            self.fields["password"].widget.render_value = False


class SecureAdminSite(OTPAdminSite):
    login_form = AdminLogin
    login_template = "admin/secure_login.html"

    def __init__(self):
        super().__init__(name="admin")

    site_title = "ManageBills Admin"
    enable_nav_sidebar = False

    def each_context(self, request):
        from ledger import console, razorpay

        context = super().each_context(request)
        if context["has_permission"]:
            context["navigation"] = console.navigation(request, context["available_apps"])
            context["gateway_mode"] = (
                "Test" if razorpay.test_mode() else "Live" if razorpay.configured() else "Offline"
            )
        return context

    def index(self, request, extra_context=None):
        from ledger.console import dashboard

        return dashboard(request)

    def get_urls(self):
        from django.urls import path

        from ledger import console

        return [
            path("reports/", self.admin_view(console.payments), {"reports": True}, name="reports"),
            path("find/", self.admin_view(console.find), name="find"),
            path("activity/", self.admin_view(console.activity), name="activity"),
        ] + super().get_urls()
