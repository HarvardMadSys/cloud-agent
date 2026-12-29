/** Reads what is entered, else what is saved. */
type SettingReader = (key: string) => string;

const EMAIL_PROVIDER = 'accounts.email_provider';
const SMS_ENABLED = 'accounts.sms_enabled';
const SMS_PROVIDER = 'accounts.sms_provider';
const TENCENT_CREDENTIALS = new Set([
  'accounts.tencent_secret_id',
  'accounts.tencent_secret_key',
  'accounts.tencent_token',
]);

// Match the server's readers: delivery.py strips the email provider and treats empty as smtp;
// sms.py compares the SMS provider exactly.
function emailProvider(read: SettingReader): string {
  return read(EMAIL_PROVIDER).trim() || 'smtp';
}

function tencentSmsActive(read: SettingReader): boolean {
  return read(SMS_ENABLED) === 'true' && read(SMS_PROVIDER) === 'tencent';
}

/**
 * The setting to change before `key` applies, or null when it applies now. Fields that do not apply
 * are not shown, counted or searched, and a link to one opens this setting. Hiding a value never
 * writes it.
 */
export function inactiveSettingGovernor(key: string, read: SettingReader): string | null {
  if (key.startsWith('accounts.smtp_')) {
    return emailProvider(read) === 'smtp' ? null : EMAIL_PROVIDER;
  }
  if (key.startsWith('accounts.tencent_ses_')) {
    return emailProvider(read) === 'tencent_ses' ? null : EMAIL_PROVIDER;
  }
  if (TENCENT_CREDENTIALS.has(key)) {
    return emailProvider(read) === 'tencent_ses' || tencentSmsActive(read) ? null : EMAIL_PROVIDER;
  }
  const smsSetting = key.startsWith('accounts.sms_') || key.startsWith('accounts.tencent_sms_');
  if (smsSetting && key !== SMS_ENABLED && read(SMS_ENABLED) !== 'true') return SMS_ENABLED;
  if (key.startsWith('accounts.tencent_sms_') && read(SMS_PROVIDER) !== 'tencent') {
    return SMS_PROVIDER;
  }
  return null;
}

/** Search words that lead to a governing setting while the fields it controls are hidden. */
export const GOVERNING_SEARCH_KEYWORDS: ReadonlyMap<string, string[]> = new Map([
  [EMAIL_PROVIDER, ['mail', 'SMTP', 'Tencent SES', 'Tencent Cloud credentials']],
  [SMS_ENABLED, ['SMS', 'text message', 'phone', 'Tencent SMS']],
  [SMS_PROVIDER, ['SMS', 'Tencent SMS']],
]);
