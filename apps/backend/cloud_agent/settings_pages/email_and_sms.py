"""Settings → Email and SMS: how the service reaches people."""

from __future__ import annotations

from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage


def _ses_template(
    key: str,
    label: str,
    *,
    former_label: str,
    env: str,
    description: str = "0 means no template. Verification and password reset are required.",
    guide: str = "",
) -> Setting:
    """The number Tencent gave the template of one kind of mail."""
    return Setting(
        key,
        label,
        former_label=former_label,
        default=0,
        minimum=0,
        maximum=2**31 - 1,
        zero="None",
        env=env,
        description=description,
        guide=guide,
    )


PAGE = SettingsPage(
    key="messages",
    title="Email and SMS",
    section="Service",
    groups=(
        SettingGroup(
            "Email",
            (
                Setting(
                    "accounts.email_provider",
                    "Send email with",
                    former_label="Email provider",
                    search_words="mail SMTP Tencent SES Tencent Cloud credentials",
                    default="smtp",
                    choices={"smtp": "SMTP", "tencent_ses": "Tencent SES"},
                    keep_refused_saved_value=True,
                    env="AGENT_LOCAL_EMAIL_PROVIDER",
                    description="Mail that one cannot send never goes through the other.",
                ),
            ),
        ),
        SettingGroup(
            "Email",
            (
                Setting(
                    "accounts.smtp_host",
                    "SMTP host",
                    default="",
                    env="AGENT_SMTP_HOST",
                ),
                Setting(
                    "accounts.smtp_port",
                    "SMTP port",
                    default=0,
                    minimum=0,
                    maximum=65_535,
                    unit="port",
                    zero="Automatic",
                    env="AGENT_SMTP_PORT",
                    description="0 uses 465 for implicit TLS and 587 otherwise.",
                ),
                Setting(
                    "accounts.smtp_security",
                    "SMTP security",
                    default="starttls",
                    choices={"starttls": "STARTTLS", "tls": "TLS", "none": "None"},
                    keep_refused_saved_value=True,
                    env="AGENT_SMTP_SECURITY",
                    description="tls is implicit TLS. none sends unencrypted, for a local relay.",
                ),
                Setting(
                    "accounts.smtp_username",
                    "SMTP username",
                    default="",
                    env="AGENT_SMTP_USERNAME",
                ),
                Setting(
                    "accounts.smtp_password",
                    "SMTP password",
                    default="",
                    secret=True,
                    sent_to=("accounts.smtp_host", "accounts.smtp_port", "accounts.smtp_security"),
                    env="AGENT_SMTP_PASSWORD",
                    description="Sent only to the SMTP host, port and security it was saved with.",
                    guide="operations.md#editing-settings",
                ),
                Setting(
                    "accounts.smtp_from",
                    "Sender address",
                    default="",
                    env="AGENT_SMTP_FROM",
                ),
            ),
            when=({"accounts.email_provider": "smtp"},),
        ),
        SettingGroup(
            "Email",
            (
                Setting(
                    "accounts.tencent_ses_from_email",
                    "Sender address",
                    former_label="Tencent SES sender address",
                    default="",
                    env="AGENT_TENCENT_SES_FROM_EMAIL",
                ),
                Setting(
                    "accounts.tencent_ses_from_name",
                    "Sender name",
                    former_label="Tencent SES sender name",
                    default="",
                    env="AGENT_TENCENT_SES_FROM_NAME",
                ),
                Setting(
                    "accounts.tencent_ses_region",
                    "Region",
                    former_label="Tencent SES region",
                    default="ap-guangzhou",
                    choices={"ap-guangzhou": "Guangzhou", "ap-hongkong": "Hong Kong"},
                    env="AGENT_TENCENT_SES_REGION",
                ),
            ),
            when=({"accounts.email_provider": "tencent_ses"},),
        ),
        SettingGroup(
            "Email templates",
            (
                _ses_template(
                    "accounts.tencent_ses_template_verification",
                    "Verify address",
                    former_label="Tencent SES verification template ID",
                    env="AGENT_TENCENT_SES_TEMPLATE_VERIFICATION",
                ),
                _ses_template(
                    "accounts.tencent_ses_template_verification_code",
                    "Verify address with a code",
                    former_label="Tencent SES verification template with code ID",
                    env="AGENT_TENCENT_SES_TEMPLATE_VERIFICATION_CODE",
                    description=(
                        "A template that also shows a six-digit code. 0 means none: verification "
                        "mail carries its link alone."
                    ),
                    guide="configuration.md#accounts",
                ),
                _ses_template(
                    "accounts.tencent_ses_template_password_reset",
                    "Reset password",
                    former_label="Tencent SES password reset template ID",
                    env="AGENT_TENCENT_SES_TEMPLATE_PASSWORD_RESET",
                ),
                _ses_template(
                    "accounts.tencent_ses_template_approval",
                    "Approved",
                    former_label="Tencent SES approval template ID",
                    env="AGENT_TENCENT_SES_TEMPLATE_APPROVAL",
                ),
                _ses_template(
                    "accounts.tencent_ses_template_rejection",
                    "Declined",
                    former_label="Tencent SES rejection template ID",
                    env="AGENT_TENCENT_SES_TEMPLATE_REJECTION",
                ),
                _ses_template(
                    "accounts.tencent_ses_template_admin_signup",
                    "New application",
                    former_label="Tencent SES new application template ID",
                    env="AGENT_TENCENT_SES_TEMPLATE_ADMIN_SIGNUP",
                ),
                _ses_template(
                    "accounts.tencent_ses_template_notice",
                    "Plain notice",
                    former_label="Tencent SES plain notice template ID",
                    env="AGENT_TENCENT_SES_TEMPLATE_NOTICE",
                ),
            ),
            when=({"accounts.email_provider": "tencent_ses"},),
        ),
        SettingGroup(
            "Text messages",
            (
                Setting(
                    "accounts.sms_provider",
                    "Send text messages with",
                    former_label="Text message provider",
                    search_words="SMS Tencent SMS",
                    default="none",
                    choices={"none": "Nothing", "tencent": "Tencent SMS"},
                    env="AGENT_LOCAL_SMS_PROVIDER",
                ),
            ),
        ),
        SettingGroup(
            "Text messages",
            (
                Setting(
                    "accounts.tencent_sms_app_id",
                    "Application ID",
                    former_label="Tencent SMS application ID",
                    default="",
                    env="AGENT_TENCENT_SMS_SDK_APP_ID",
                ),
                Setting(
                    "accounts.tencent_sms_sign_name",
                    "Signature",
                    former_label="Tencent SMS signature",
                    default="",
                    env="AGENT_TENCENT_SMS_SIGN_NAME",
                ),
                Setting(
                    "accounts.tencent_sms_template_id",
                    "Template ID",
                    former_label="Tencent SMS template ID",
                    default="",
                    env="AGENT_TENCENT_SMS_TEMPLATE_ID",
                    description="An approved template taking the code and its lifetime in minutes.",
                ),
                Setting(
                    "accounts.tencent_sms_region",
                    "Region",
                    former_label="Tencent SMS region",
                    default="ap-guangzhou",
                    env="AGENT_TENCENT_SMS_REGION",
                ),
            ),
            when=({"accounts.sms_provider": "tencent"},),
        ),
        SettingGroup(
            "Tencent Cloud account",
            (
                Setting(
                    "accounts.tencent_secret_id",
                    "SecretId",
                    former_label="Tencent Cloud SecretId",
                    default="",
                    secret=True,
                    env="AGENT_TENCENT_CLOUD_SECRET_ID",
                ),
                Setting(
                    "accounts.tencent_secret_key",
                    "SecretKey",
                    former_label="Tencent Cloud SecretKey",
                    default="",
                    secret=True,
                    env="AGENT_TENCENT_CLOUD_SECRET_KEY",
                ),
                Setting(
                    "accounts.tencent_token",
                    "Session token",
                    former_label="Tencent Cloud session token",
                    default="",
                    secret=True,
                    env="AGENT_TENCENT_CLOUD_TOKEN",
                    description="Only for temporary credentials.",
                ),
            ),
            when=({"accounts.email_provider": "tencent_ses"}, {"accounts.sms_provider": "tencent"}),
        ),
    ),
)
