import { describe, expect, it } from 'vitest';

import type { AdminOverview, AdminSecurityChecks } from '@/lib/api/adminOverview';

import type { ServerSummary } from '../hosts/serverStatus';
import { attentionItems } from './attention';

const NOW = Date.UTC(2026, 11, 21, 12);
const iso = (time: number) => new Date(time).toISOString();
const DAY = 86_400_000;

function overview(pending: number, failed: number): AdminOverview {
  return {
    generated_at: iso(NOW),
    pending_applications: {
      count: pending,
      oldest_submitted_at: pending > 0 ? iso(NOW - 10 * DAY) : null,
    },
    failed_turns: { count: failed, since: iso(NOW - DAY), until: iso(NOW) },
    sensitive_events: [],
  };
}

const server = (name: string, status: string) => ({ key: name, name, status }) as ServerSummary;

function security(statuses: ('failed' | 'warning' | 'passed')[]): AdminSecurityChecks {
  const [signup, captcha, webhook, page] = statuses;
  return {
    generated_at: iso(NOW),
    checks: [
      {
        id: 'signup',
        status: signup,
        signup_open: true,
        approval: 'manual',
        signup_domains: 0,
        provider_approves: false,
      },
      { id: 'captcha', status: captcha, signup_open: true, configured: false, site_key_set: false },
      { id: 'alert_webhook', status: webhook, setting: 'alert_webhook_url', configured: false },
      { id: 'status_page', status: page, setting: 'site.status_url', configured: false },
    ],
  };
}

const lines = (items: ReturnType<typeof attentionItems>) =>
  items.map((item) => `${item.tone} | ${item.text} | ${item.action} -> ${item.href}`);

describe('what needs attention', () => {
  it('has one line for each count the areas show, in their order, leading where they lead', () => {
    const items = attentionItems(
      {
        overview: overview(3, 1),
        servers: [server('a', 'online'), server('b', 'offline'), server('c', 'Not created')],
        security: security(['failed', 'failed', 'warning', 'passed']),
      },
      NOW,
    );
    expect(lines(items)).toEqual([
      'warning | 3 applications waiting for review, the oldest for 10 days | Review -> /admin/users?status=pending',
      `error | 1 turn created in the last 24 hours failed | Open in Activity -> /admin/activity?level=turns&since=${encodeURIComponent(iso(NOW - DAY))}&until=${encodeURIComponent(iso(NOW))}&state=failed`,
      'warning | 2 of 3 servers not online: b (Offline), c (Not created) | Open Servers -> /admin/servers',
      'error | 2 security checks failed: Public sign-up, Captcha | See the checks -> #overview-security',
      'warning | 1 security check has a warning: Alert webhook | See the checks -> #overview-security',
    ]);
  });

  it('has no line when nothing is waiting, failed, offline or flagged', () => {
    expect(
      attentionItems(
        {
          overview: overview(0, 0),
          servers: [server('a', 'Online')],
          security: security(['passed', 'passed', 'passed', 'passed']),
        },
        NOW,
      ),
    ).toEqual([]);
  });

  it('leaves out what has not been read, and counts past five names', () => {
    const servers = Array.from({ length: 7 }, (_, index) => server(`s${index}`, 'offline'));
    const items = attentionItems({ overview: null, servers, security: null }, NOW);
    expect(items.map((item) => item.text)).toEqual([
      '7 of 7 servers not online: s0 (Offline), s1 (Offline), s2 (Offline), s3 (Offline), s4 (Offline) and 2 more',
    ]);
  });
});
