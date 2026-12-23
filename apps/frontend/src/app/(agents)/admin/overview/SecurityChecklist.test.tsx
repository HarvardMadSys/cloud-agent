// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AdminSecurityChecks } from '@/lib/api/adminOverview';

import { SecurityChecklist } from './SecurityChecklist';

const NOW = Date.UTC(2026, 11, 21, 12);
const iso = (time: number) => new Date(time).toISOString();
const DAY = 86_400_000;

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** Sign-up open, nothing else set, the shared token in use. */
function atRisk(): AdminSecurityChecks {
  return {
    generated_at: iso(NOW),
    checks: [
      {
        id: 'signup',
        status: 'failed',
        signup_open: true,
        approval: 'domains',
        signup_domains: 0,
        provider_approves: false,
      },
      {
        id: 'captcha',
        status: 'failed',
        signup_open: true,
        configured: false,
        site_key_set: false,
      },
      { id: 'alert_webhook', status: 'warning', setting: 'alert_webhook_url', configured: false },
      { id: 'status_page', status: 'warning', setting: 'site.status_url', configured: false },
      {
        id: 'admin_token_use',
        status: 'warning',
        token_set: true,
        actions: 3,
        latest_at: iso(NOW - 2 * 3_600_000),
        since: iso(NOW - 7 * DAY),
      },
      { id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 },
    ],
  };
}

function allPassed(): AdminSecurityChecks {
  return {
    generated_at: iso(NOW),
    checks: [
      {
        id: 'signup',
        status: 'passed',
        signup_open: false,
        approval: 'manual',
        signup_domains: 0,
        provider_approves: false,
      },
      { id: 'captcha', status: 'passed', signup_open: false, configured: true, site_key_set: true },
      { id: 'alert_webhook', status: 'passed', setting: 'alert_webhook_url', configured: true },
      { id: 'status_page', status: 'passed', setting: 'site.status_url', configured: true },
      {
        id: 'admin_token_use',
        status: 'passed',
        token_set: false,
        actions: 0,
        latest_at: null,
        since: iso(NOW - 7 * DAY),
      },
      { id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 },
    ],
  };
}

function show(data: AdminSecurityChecks | null, over: { error?: string; retry?: () => void } = {}) {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  render(
    <SecurityChecklist
      read={{
        data,
        error: over.error ?? null,
        loading: false,
        stale: data !== null && over.error !== undefined,
        retry: over.retry ?? vi.fn(),
      }}
    />,
  );
  return screen.getByRole('region', { name: 'Security checklist' });
}

function statuses(card: HTMLElement) {
  return within(card)
    .getAllByRole('listitem')
    .map((item) => {
      const [status, title] = [...item.children].map((child) => child.textContent);
      return `${status} · ${title}`;
    });
}

describe('the security checklist card', () => {
  it('flags what is at risk and keeps what passed in the list', () => {
    const card = show(atRisk());
    expect(statuses(card)).toEqual([
      'Failed · Public sign-up',
      'Failed · Captcha',
      'Warning · Alert webhook',
      'Warning · Status page',
      'Warning · Shared admin token',
      'Passed · Credential length',
    ]);
    expect(card).toHaveTextContent('2 failed · 3 warnings · 1 passed');
    expect(card).toHaveTextContent(
      '3 actions in the last 7 days used ADMIN_TOKEN, most recently 2 h ago. They name no person.',
    );
  });

  it('links each check to where it is fixed', () => {
    const card = show(atRisk());
    const link = (name: string) => within(card).getByRole('link', { name });
    expect(link('Approval settings')).toHaveAttribute(
      'href',
      '/admin/settings#application-setting-accounts.approval_policy',
    );
    expect(link('Captcha settings')).toHaveAttribute(
      'href',
      '/admin/settings#application-setting-accounts.turnstile_secret_key',
    );
    expect(link('Alert webhook setting')).toHaveAttribute(
      'href',
      '/admin/settings#application-setting-alert_webhook_url',
    );
    expect(link('Status page setting')).toHaveAttribute(
      'href',
      '/admin/settings#application-setting-site.status_url',
    );
    expect(link('Show in audit log').getAttribute('href')).toMatch(
      /^\/admin\/audit\?actor=admin-token&from=\d{4}-\d{2}-\d{2}$/,
    );
    const guide = link('Read the guide');
    expect(guide).toHaveAttribute(
      'href',
      'https://doc.agent.hybridinference.org/configuration.html#own-secrets',
    );
    expect(guide).toHaveAttribute('target', '_blank');
    expect(guide).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('links a sign-up row failing for two reasons to both fixes', () => {
    const checks = atRisk();
    checks.checks[0] = {
      id: 'signup',
      status: 'failed',
      signup_open: true,
      approval: 'domains',
      signup_domains: 0,
      provider_approves: true,
    };
    const card = show(checks);
    const signup = within(card).getAllByRole('listitem')[0];
    expect(
      within(signup)
        .getAllByRole('link')
        .map((link) => [link.textContent, link.getAttribute('href')]),
    ).toEqual([
      ['Approval settings', '/admin/settings#application-setting-accounts.approval_policy'],
      [
        'Provider approval setting',
        '/admin/settings#application-setting-sign_in_provider.approve_new_accounts',
      ],
    ]);
  });

  it('opens the captcha site key when only that is missing', () => {
    const checks = allPassed();
    checks.checks[1] = {
      id: 'captcha',
      status: 'passed',
      signup_open: true,
      configured: true,
      site_key_set: false,
    };
    const card = show(checks);
    expect(within(card).getByRole('link', { name: 'Captcha settings' })).toHaveAttribute(
      'href',
      '/admin/settings#application-setting-accounts.turnstile_site_key',
    );
    expect(card).toHaveTextContent(
      'The secret key is saved but the site key is empty, so the forms show no captcha and every sign-up and phone code is refused.',
    );
  });

  it('lists every check as passed when nothing needs a look', () => {
    const card = show(allPassed());
    expect(statuses(card).every((line) => line.startsWith('Passed · '))).toBe(true);
    expect(within(card).getAllByRole('listitem')).toHaveLength(6);
    expect(card).toHaveTextContent('6 passed');
    expect(card).toHaveTextContent('Off. Nobody can create an account by signing up.');
    expect(card).toHaveTextContent(
      'ADMIN_TOKEN is not set, and no action in the last 7 days used it.',
    );
  });

  it('has no link of its own: each check links to its own place', () => {
    const card = show(allPassed());
    const header = within(card).getByRole('heading', { name: 'Security checklist' });
    expect(header.closest('div')?.parentElement?.querySelector('a')).toBeNull();
  });

  it('says when its read failed and reads again on Retry', () => {
    const retry = vi.fn();
    const card = show(null, { error: 'Database unavailable', retry });
    expect(within(card).getByRole('alert')).toHaveTextContent(/^Database unavailableRetry$/);
    fireEvent.click(within(card).getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('keeps the checks of the read before a failed one, and says that they are old', () => {
    const card = show(allPassed(), { error: 'Database unavailable' });
    expect(within(card).getByRole('alert')).toHaveTextContent(
      'Database unavailable. What follows is from the previous read.',
    );
    expect(statuses(card).length).toBeGreaterThan(0);
  });
});
