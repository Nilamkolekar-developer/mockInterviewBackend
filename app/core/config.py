from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_KEY = "dev-only-key-change-me-before-you-go-live"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "dev"
    secret_key: str = DEV_KEY
    database_url: str = "sqlite:///./mock_interview.db"
    cors_origins: str = "*"
    test_payment: bool = False
    timezone: str = "Asia/Kolkata"
    token_days: int = 7

    # Email. Without smtp_host the server only writes the email name in the terminal.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = ""

    # Razorpay. Without both keys the app uses TEST_PAYMENT, if that is true.
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    # Web address of the Flutter app, for example https://myapp.com. After paying, Razorpay opens the receipt there.
    app_url: str = ""

    @property
    def payment_mode(self) -> str:
        """razorpay, test or off"""
        if self.razorpay_key_id and self.razorpay_key_secret:
            return "razorpay"
        return "test" if self.test_payment else "off"

    # Shown to candidates and interviewers as "Need help?"
    support_contact: str = ""


settings = Settings()

if settings.env == "prod":
    if settings.secret_key == DEV_KEY or len(settings.secret_key) < 32:
        raise RuntimeError("Set a SECRET_KEY of 32 or more letters in .env")
    if settings.test_payment:
        raise RuntimeError("TEST_PAYMENT must be false in the live app")