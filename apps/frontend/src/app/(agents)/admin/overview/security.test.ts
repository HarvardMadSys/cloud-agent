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
      expect(off.fixes).toEqual([
        { href: settingHref('accounts.signup_enabled'), label: 'Sign-up settings' },
      ]);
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
      const approval = {
        href: settingHref('accounts.approval_policy'),
        label: 'Approval settings',
      };
      const provider = {
        href: settingHref('sign_in_provider.approve_new_accounts'),
        label: 'Provider approval setting',
      };

      const everyone = row(signup({ status: 'failed', approval: 'domains' }));
      expect(everyone.line).toBe(
        "On, and new accounts can use agents without an administrator's approval: the domains approval policy has an empty domain list.",
      );
      expect(everyone.fixes).toEqual([approval]);

      const byProvider = row(signup({ status: 'failed', provider_approves: true }));
      expect(byProvider.line).toMatch(/: the sign-in provider approves the accounts it creates\.$/);
      expect(byProvider.fixes).toEqual([provider]);
    });

    it('links to the fix of each reason when it fails for two', () => {
      const both = row(signup({ status: 'failed', approval: 'domains', provider_approves: true }));
      expect(both.line).toMatch(
        /: the domains approval policy has an empty domain list and the sign-in provider approves the accounts it creates\.$/,
      );
      // In the order the line names them, so fixing one still leaves a link to the other.
      expect(both.fixes).toEqual([
        { href: settingHref('accounts.approval_policy'), label: 'Approval settings' },
        {
          href: settingHref('sign_in_provider.approve_new_accounts'),
          label: 'Provider approval setting',
        },
      ]);
    });
  });

  describe('captcha', () => {
    const captcha = (over: Partial<Extract<SecurityCheck, { id: 'captcha' }>>): SecurityCheck => ({
      id: 'captcha',
      status: 'failed',
      signup_open: true,
      configured: false,
      site_key_set: false,
      ...over,
    });
    const secretKey = settingHref('accounts.turnstile_secret_key');
    const siteKey = settingHref('accounts.turnstile_site_key');

    it('says a missing captcha matters only while sign-up is on', () => {
      expect(row(captcha({})).line).toBe(
        'Not set up while public sign-up is on. Sign-up forms check nothing but the rate limits.',
      );
      expect(row(captcha({ status: 'passed', signup_open: false })).line).toBe(
        'Not set up. Not needed while public sign-up is off.',
      );
      expect(row(captcha({ status: 'passed', configured: true, site_key_set: true })).line).toBe(
        'Sign-up forms and phone codes check a Turnstile captcha.',
      );
    });

    it('opens the secret key, which decides whether anything is checked, while it is empty', () => {
      expect(row(captcha({})).fixes).toEqual([{ href: secretKey, label: 'Captcha settings' }]);
      // The site key alone shows a captcha nobody checks.
      const siteOnly = row(captcha({ site_key_set: true }));
      expect(siteOnly.line).toBe(
        'The secret key is empty while public sign-up is on. The forms show a captcha that nothing checks, so only the rate limits apply.',
      );
      expect(siteOnly.fixes.map((fix) => fix.href)).toEqual([secretKey]);
    });

    it('opens the site key when only that is empty', () => {
      const secretOnly = row(captcha({ status: 'passed', configured: true }));
      expect(secretOnly.line).toBe(
        'The secret key is saved but the site key is empty, so the forms show no captcha and every sign-up and phone code is refused.',
      );
      expect(secretOnly.fixes).toEqual([{ href: siteKey, label: 'Captcha settings' }]);
      expect(
        row(captcha({ status: 'passed', configured: true, site_key_set: true })).fixes[0].href,
      ).toBe(secretKey);
    });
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
    expect(webhook.fixes.map((fix) => fix.href)).toEqual([settingHref('alert_webhook_url')]);
    const status = row({
      id: 'status_page',
      status: 'passed',
      setting: 'site.status_url',
      configured: true,
    });
    expect(status.line).toBe('Set. The header links to it.');
    expect(status.fixes.map((fix) => fix.href)).toEqual([settingHref('site.status_url')]);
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
      const [fix] = row(token({})).fixes;
      const link = new URL(fix.href, 'https://agent.example');
      expect(link.pathname).toBe('/admin/audit');
      const since = new Date(WEEK_AGO);
      const day = `${since.getFullYear()}-${String(since.getMonth() + 1).padStart(2, '0')}-${String(since.getDate()).padStart(2, '0')}`;
      expect(Object.fromEntries(link.searchParams)).toEqual({ actor: 'admin-token', from: day });
      expect(sharedTokenAuditHref(WEEK_AGO)).toBe(fix.href);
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
    expect(weak.fixes).toEqual([
      {
        href: 'https://doc.agent.hybridinference.org/configuration.html#own-secrets',
        label: 'Read the guide',
        external: true,
      },
    ]);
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
