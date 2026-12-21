import { describe, expect, it } from 'vitest';

import type { SecurityCheck } from '@/lib/api/adminOverview';

import { checklistSummary, checkRow, settingHref, sharedTokenAuditHref } from './security';

const NOW = Date.UTC(2026, 11, 21, 12);
const GENERATED = new Date(NOW).toISOString();
const WEEK_AGO = new Date(NOW - 7 * 86_400_000).toISOString();

const row = (check: SecurityCheck) => checkRow(check, GENERATED, NOW);

describe('the security checklist rows', () => {
  it('opens a setting on its own field in Settings', () => {
    expect(settingHref('accounts.signup_enabled')).toBe(
      '/admin/settings#application-setting-accounts.signup_enabled',
    );
  });

  describe('public sign-up', () => {
    const signup = (over: Partial<Extract<SecurityCheck, { id: 'signup' }>>): SecurityCheck => ({
      id: 'signup',
      status: 'warning',
      signup_open: true,
      approval: 'manual',
      signup_domains: 0,
      provider_approves: false,
      ...over,
    });

    it('says when it is off', () => {
      const off = row(signup({ status: 'passed', signup_open: false }));
      expect(off.line).toBe('Off. Nobody can create an account by signing up.');
      expect(off.fix.href).toBe(settingHref('accounts.signup_enabled'));
    });

    it('says new accounts still wait for an administrator', () => {
      expect(row(signup({})).line).toBe(
        "On. New accounts wait for an administrator's approval before they can use agents.",
      );
    });

    it('counts the listed domains approved without review', () => {
      expect(row(signup({ approval: 'domains', signup_domains: 2 })).line).toBe(
        'On. Accounts with a verified address at one of the 2 listed domains are approved without review; the rest wait for an administrator.',
      );
    });

    it('says why anyone who signs up gets agent use, and opens what decides it', () => {
      const everyone = row(signup({ status: 'failed', approval: 'domains' }));
      expect(everyone.line).toBe(
        "On, and new accounts can use agents without an administrator's approval: the domains approval policy has an empty domain list.",
      );
      expect(everyone.fix).toEqual({
        href: settingHref('accounts.approval_policy'),
        label: 'Approval settings',
      });

      const provider = row(signup({ status: 'failed', provider_approves: true }));
      expect(provider.line).toMatch(/: the sign-in provider approves the accounts it creates\.$/);
      expect(provider.fix.href).toBe(settingHref('sign_in_provider.approve_new_accounts'));

      const both = row(signup({ status: 'failed', approval: 'domains', provider_approves: true }));
      expect(both.line).toMatch(
        /: the domains approval policy has an empty domain list and the sign-in provider approves the accounts it creates\.$/,
      );
    });
  });

  it('says a missing captcha matters only while sign-up is on', () => {
    const missing = row({ id: 'captcha', status: 'failed', signup_open: true, configured: false });
    expect(missing.line).toBe(
      'Not set up while public sign-up is on. Sign-up forms check nothing but the rate limits.',
    );
    expect(missing.fix.href).toBe(settingHref('accounts.turnstile_site_key'));
    expect(
      row({ id: 'captcha', status: 'passed', signup_open: false, configured: false }).line,
    ).toBe('Not set up. Not needed while public sign-up is off.');
    expect(row({ id: 'captcha', status: 'passed', signup_open: true, configured: true }).line).toBe(
      'Sign-up forms and phone codes check a Turnstile captcha.',
    );
  });

  it('opens the alert webhook and status page settings by the key the server names', () => {
    const webhook = row({
      id: 'alert_webhook',
      status: 'warning',
      setting: 'alert_webhook_url',
      configured: false,
    });
    expect(webhook.line).toBe(
      "Not set. Queue and server alerts reach only the control plane's logs.",
    );
    expect(webhook.fix.href).toBe(settingHref('alert_webhook_url'));
    const status = row({
      id: 'status_page',
      status: 'passed',
      setting: 'site.status_url',
      configured: true,
    });
    expect(status.line).toBe('Set. The header links to it.');
    expect(status.fix.href).toBe(settingHref('site.status_url'));
  });

  describe('the shared admin token', () => {
    const token = (
      over: Partial<Extract<SecurityCheck, { id: 'admin_token_use' }>>,
    ): SecurityCheck => ({
      id: 'admin_token_use',
      status: 'passed',
      token_set: true,
      actions: 0,
      latest_at: null,
      since: WEEK_AGO,
      ...over,
    });

    it('counts its recorded actions in the window and says when the last was', () => {
      const used = row(
        token({
          status: 'warning',
          actions: 4,
          latest_at: new Date(NOW - 3 * 3_600_000).toISOString(),
        }),
      );
      expect(used.line).toBe(
        '4 actions in the last 7 days used ADMIN_TOKEN, most recently 3 h ago. They name no person.',
      );
      expect(row(token({ status: 'warning', actions: 1, token_set: false })).line).toBe(
        '1 action in the last 7 days used ADMIN_TOKEN. They name no person. The token is no longer set.',
      );
    });

    it('says when it was not used, or is not set', () => {
      expect(row(token({})).line).toBe('ADMIN_TOKEN is set and was not used in the last 7 days.');
      expect(row(token({ token_set: false })).line).toBe(
        'ADMIN_TOKEN is not set, and no action in the last 7 days used it.',
      );
    });

    it('opens the audit log narrowed to the token from the day the window starts', () => {
      const link = new URL(row(token({})).fix.href, 'https://agent.example');
      expect(link.pathname).toBe('/admin/audit');
      const since = new Date(WEEK_AGO);
      const day = `${since.getFullYear()}-${String(since.getMonth() + 1).padStart(2, '0')}-${String(since.getDate()).padStart(2, '0')}`;
      expect(Object.fromEntries(link.searchParams)).toEqual({ actor: 'admin-token', from: day });
      expect(sharedTokenAuditHref(WEEK_AGO)).toBe(row(token({})).fix.href);
    });
  });

  it('names a short credential, never more, and links the guide for the environment', () => {
    const weak = row({
      id: 'weak_credentials',
      status: 'failed',
      credentials: ['ADMIN_TOKEN'],
      minimum_bytes: 32,
    });
    expect(weak.line).toBe(
      "ADMIN_TOKEN is shorter than 32 bytes. Replace it with at least 32 bytes of random data in the deployment's environment and restart the control plane.",
    );
    expect(weak.fix).toEqual({
      href: 'https://doc.agent.hybridinference.org/configuration.html#own-secrets',
      label: 'Read the guide',
      external: true,
    });
    expect(
      row({ id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 }).line,
    ).toBe('ADMIN_TOKEN is at least 32 bytes, or not set.');
  });

  it('sums up the statuses, leaving out what is none', () => {
    expect(
      checklistSummary([
        { status: 'passed' },
        { status: 'warning' },
        { status: 'failed' },
        { status: 'warning' },
      ]),
    ).toBe('1 failed · 2 warnings · 1 passed');
    expect(checklistSummary([{ status: 'passed' }, { status: 'passed' }])).toBe('2 passed');
  });
});
