from django_otp.admin import OTPAdminSite


class SecureAdminSite(OTPAdminSite):
    def __init__(self):
        super().__init__(name="admin")
