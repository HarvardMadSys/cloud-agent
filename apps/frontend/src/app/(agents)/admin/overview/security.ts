// What the Overview's security checklist says about each check and where it
// leads. The checks themselves, their order and when each passes, warns or
// fails are listed once, in the backend's
// `cloud_agent/api/admin_security_checks.py`; this file only words them:
//
// - Public sign-up: on or off, and who gets agent use without an
//   administrator's approval.
// - Captcha: whether sign-up forms check one while sign-up is on.
// - Alert webhook and Status page: whether each setting is set.
// - Shared admin token: actions recorded with `ADMIN_TOKEN` in the last week,
//   which name no person.
// - Credential length: a credential shorter than the minimum.
//
// Each row links to the exact place that fixes it: a setting's field in
// Admin → Settings, the audit log narrowed to the shared token, or the guide
// for what is set in the deployment's environment. A row that fails for two
// reasons links to the fix of each.

import type { SecurityCheck, SecurityCheckStatus } from '@/lib/api/adminOverview';

import { describeWhen } from '../audit/describe';
import { guideUrl } from '../settings/SettingHelp';
import { AUDIT_HREF } from './present';

/** The actor id the audit trail records for the shared `ADMIN_TOKEN`. */
const SHARED_TOKEN_ACTOR = 'admin-token';

const DAY_MS = 86_400_000;

export interface CheckFix {
  href: string;
  label: string;
  /** A page outside the app, opened in a new tab. */
  external?: boolean;
}

export interface CheckRow {
  id: SecurityCheck['id'];
  title: string;
  status: SecurityCheckStatus;
  line: string;
  /** Where it is fixed: one place, or one for each reason the row names. */
  fixes: CheckFix[];
}

/** A setting's field in Admin → Settings, opened on its tab and focused. */
export function settingHref(key: string): string {
  return `/admin/settings#application-setting-${encodeURIComponent(key)}`;
}

/** The viewer's own calendar day of an instant, as the audit log's From filter takes it. */
function localDay(iso: string): string {
  const day = new Date(iso);
  const two = (value: number) => String(value).padStart(2, '0');
  return `${day.getFullYear()}-${two(day.getMonth() + 1)}-${two(day.getDate())}`;
}

/** The audit log narrowed to the shared token's entries from the day the window starts. */
export function sharedTokenAuditHref(since: string): string {
  const params = new URLSearchParams({ actor: SHARED_TOKEN_ACTOR, from: localDay(since) });
  return `${AUDIT_HREF}?${params}`;
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** "A", "A and B", "A, B and C". */
function listed(names: string[]): string {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

const APPROVAL_FIX: CheckFix = {
  href: settingHref('accounts.approval_policy'),
  label: 'Approval settings',
};

const PROVIDER_FIX: CheckFix = {
  href: settingHref('sign_in_provider.approve_new_accounts'),
  label: 'Provider approval setting',
};

function signupRow(check: Extract<SecurityCheck, { id: 'signup' }>): CheckRow {
  const row = { id: check.id, title: 'Public sign-up', status: check.status };
  const fixes = [{ href: settingHref('accounts.signup_enabled'), label: 'Sign-up settings' }];
  if (!check.signup_open) {
    return { ...row, line: 'Off. Nobody can create an account by signing up.', fixes };
  }
  const everyone = check.approval === 'domains' && check.signup_domains === 0;
  if (everyone || check.provider_approves) {
    const reasons: string[] = [];
    const reasonFixes: CheckFix[] = [];
    if (everyone) {
      reasons.push('the domains approval policy has an empty domain list');
      reasonFixes.push(APPROVAL_FIX);
    }
    if (check.provider_approves) {
      reasons.push('the sign-in provider approves the accounts it creates');
      reasonFixes.push(PROVIDER_FIX);
    }
    return {
      ...row,
      line: `On, and new accounts can use agents without an administrator's approval: ${listed(reasons)}.`,
      fixes: reasonFixes,
    };
  }
  if (check.approval === 'domains') {
    return {
      ...row,
      line: `On. Accounts with a verified address at one of the ${plural(check.signup_domains, 'listed domain', 'listed domains')} are approved without review; the rest wait for an administrator.`,
      fixes,
    };
  }
  return {
    ...row,
    line: "On. New accounts wait for an administrator's approval before they can use agents.",
    fixes,
  };
}

function captchaLine(check: Extract<SecurityCheck, { id: 'captcha' }>): string {
  if (check.configured) {
    return check.site_key_set
      ? 'Sign-up forms and phone codes check a Turnstile captcha.'
      : 'The secret key is saved but the site key is empty, so the forms show no captcha and every sign-up and phone code is refused.';
  }
  if (!check.signup_open) return 'Not set up. Not needed while public sign-up is off.';
  return check.site_key_set
    ? 'The secret key is empty while public sign-up is on. The forms show a captcha that nothing checks, so only the rate limits apply.'
    : 'Not set up while public sign-up is on. Sign-up forms check nothing but the rate limits.';
}

function captchaRow(check: Extract<SecurityCheck, { id: 'captcha' }>): CheckRow {
  // The secret key decides whether anything is checked, so it is the field to
  // open unless it is saved and only the site key is missing.
  const key =
    check.configured && !check.site_key_set
      ? 'accounts.turnstile_site_key'
      : 'accounts.turnstile_secret_key';
  return {
    id: check.id,
    title: 'Captcha',
    status: check.status,
    line: captchaLine(check),
    fixes: [{ href: settingHref(key), label: 'Captcha settings' }],
  };
}

function settingRow(
  check: Extract<SecurityCheck, { id: 'alert_webhook' | 'status_page' }>,
): CheckRow {
  const webhook = check.id === 'alert_webhook';
  const line = webhook
    ? check.configured
      ? 'Set. Queue and server alerts are posted to it.'
      : "Not set. Queue and server alerts reach only the control plane's logs."
    : check.configured
      ? 'Set. The header links to it.'
      : 'Not set. During an outage, people have no status page to check.';
  return {
    id: check.id,
    title: webhook ? 'Alert webhook' : 'Status page',
    status: check.status,
    line,
    fixes: [
      {
        href: settingHref(check.setting),
        label: webhook ? 'Alert webhook setting' : 'Status page setting',
      },
    ],
  };
}

function adminTokenRow(
  check: Extract<SecurityCheck, { id: 'admin_token_use' }>,
  generatedAt: string,
  now: number,
): CheckRow {
  const days = Math.round((Date.parse(generatedAt) - Date.parse(check.since)) / DAY_MS);
  const window = `the last ${plural(days, 'day', 'days')}`;
  let line: string;
  if (check.actions > 0) {
    const latest = check.latest_at ? `, most recently ${describeWhen(check.latest_at, now)}` : '';
    line = `${plural(check.actions, 'action', 'actions')} in ${window} used ADMIN_TOKEN${latest}. They name no person.`;
    if (!check.token_set) line += ' The token is no longer set.';
  } else {
    line = check.token_set
      ? `ADMIN_TOKEN is set and was not used in ${window}.`
      : `ADMIN_TOKEN is not set, and no action in ${window} used it.`;
  }
  return {
    id: check.id,
    title: 'Shared admin token',
    status: check.status,
    line,
    fixes: [{ href: sharedTokenAuditHref(check.since), label: 'Show in audit log' }],
  };
}

function weakCredentialsRow(check: Extract<SecurityCheck, { id: 'weak_credentials' }>): CheckRow {
  const bytes = `${check.minimum_bytes} bytes`;
  const names = check.credentials;
  const line =
    names.length > 0
      ? `${listed(names)} ${names.length === 1 ? 'is' : 'are'} shorter than ${bytes}. Replace ${names.length === 1 ? 'it' : 'them'} with at least ${bytes} of random data in the deployment's environment and restart the control plane.`
      : `ADMIN_TOKEN is at least ${bytes}, or not set.`;
  return {
    id: check.id,
    title: 'Credential length',
    status: check.status,
    line,
    fixes: [
      {
        href: guideUrl('configuration.md#own-secrets'),
        label: 'Read the guide',
        external: true,
      },
    ],
  };
}

/** One check as the card lists it. */
export function checkRow(check: SecurityCheck, generatedAt: string, now = Date.now()): CheckRow {
  if (check.id === 'signup') return signupRow(check);
  if (check.id === 'captcha') return captchaRow(check);
  if (check.id === 'admin_token_use') return adminTokenRow(check, generatedAt, now);
  if (check.id === 'weak_credentials') return weakCredentialsRow(check);
  return settingRow(check);
}

const STATUS_ORDER: SecurityCheckStatus[] = ['failed', 'warning', 'passed'];

/** "1 failed · 3 warnings · 2 passed", leaving out what is none. */
export function checklistSummary(checks: { status: SecurityCheckStatus }[]): string {
  const words: Record<SecurityCheckStatus, [string, string]> = {
    failed: ['failed', 'failed'],
    warning: ['warning', 'warnings'],
    passed: ['passed', 'passed'],
  };
  return STATUS_ORDER.map((status) => {
    const count = checks.filter((check) => check.status === status).length;
    return count > 0 ? plural(count, ...words[status]) : null;
  })
    .filter(Boolean)
    .join(' · ');
}
