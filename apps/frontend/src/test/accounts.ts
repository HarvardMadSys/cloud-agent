import type { AccountIdentity, AuthOptions, RunningTurns } from '@/lib/api/accounts';

const PHONE = { enabled: true, default_country_code: '86' };

/** What a deployment with email sign-up offers. */
export function authOptions(changes: Partial<AuthOptions> = {}): AuthOptions {
  return {
    signup_enabled: true,
    phone_signup_enabled: false,
    email_delivery: true,
    require_email_verification: true,
    phone: { enabled: false, default_country_code: '' },
    turnstile_site_key: '',
    terms_url: '',
    terms_text: '',
    setup_required: false,
    max_accounts_per_browser: 5,
    ...changes,
  };
}

/** The same, with sign-up and sign-in by phone as well. */
export function phoneAuthOptions(changes: Partial<AuthOptions> = {}): AuthOptions {
  return authOptions({ phone_signup_enabled: true, phone: PHONE, ...changes });
}

/** An account with a verified email address and a password. */
export function accountIdentity(changes: Partial<AccountIdentity> = {}): AccountIdentity {
  return {
    locale: null,
    email: 'me@example.edu',
    email_verified: true,
    login_name: null,
    phone: null,
    has_password: true,
    identity_verified: true,
    user_name: 'Me',
    label: 'me@example.edu',
    ...changes,
  };
}

/** An account with no cap of its own on running turns, in a deployment that sets none. */
export const defaultRunningTurns: RunningTurns = {
  mode: 'default',
  limit: null,
  default_limit: null,
};
