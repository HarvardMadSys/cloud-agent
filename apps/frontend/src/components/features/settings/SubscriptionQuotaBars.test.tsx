// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { SubscriptionSnapshot } from '@/lib/api/subscriptionLogins';
import {
  activeCooldownWindow,
  effectiveQuotaStatus,
  formatComposerQuotaNotice,
  formatCooldownLabel,
  formatQuotaReset,
  formatSnapshotUpdated,
  remainingQuotaPercent,
  quotaSummaryWindow,
} from '@/lib/subscriptionQuotaFormat';
import { loadDictionary, translate } from '@/lib/i18n/translate';
import { SubscriptionQuotaBars } from './SubscriptionQuotaBars';

const NOW = Date.parse('2026-12-25T12:00:00Z');
const tEn = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate('en', key, vars);

function snapshot(overrides: Partial<SubscriptionSnapshot> = {}): SubscriptionSnapshot {
  return {
    runtime: 'codex',
    account_label: 'alice@example.com',
    plan_tier: 'Pro',
    updated_at: '2026-12-25T11:57:00Z',
    windows: [
      {
        id: 'primary',
        label: '5h',
        used_percent: 28,
        resets_at: '2026-12-25T14:14:00Z',
        status: 'allowed',
      },
      {
        id: 'secondary',
        label: '7d',
        used_percent: 82,
        resets_at: '2026-12-31T14:00:00Z',
        status: 'warning',
      },
    ],
    ...overrides,
  };
}

afterEach(() => cleanup());

describe('SubscriptionQuotaBars', () => {
  it('renders remaining quota bars, status colors, reset times, and freshness', () => {
    render(<SubscriptionQuotaBars snapshot={snapshot()} now={NOW} />);

    const bar5h = screen.getByRole('progressbar', { name: '5h quota: 72% remaining' });
    expect(bar5h).toHaveAttribute('aria-valuenow', '72');
    expect(bar5h.firstElementChild).toHaveStyle({ width: '72%' });
    expect(bar5h.firstElementChild?.className).toContain('bg-emerald-500');
    expect(screen.getByText('72% left')).toBeInTheDocument();
    expect(screen.getByText('Resets in 2h 14m')).toBeInTheDocument();

    const bar7d = screen.getByRole('progressbar', { name: '7d quota: 18% remaining' });
    expect(bar7d).toHaveAttribute('aria-valuenow', '18');
    expect(bar7d.firstElementChild?.className).toContain('bg-amber-500');
    expect(screen.getByText('18% left')).toBeInTheDocument();
    expect(
      screen.getByText(/^Resets (?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{2}:\d{2}$/),
    ).toBeInTheDocument();

    expect(screen.getByText('Updated 3m ago')).toBeInTheDocument();
  });

  it('renders rejected status in rose/error and handles null used_percent gracefully', () => {
    render(
      <SubscriptionQuotaBars
        snapshot={snapshot({
          windows: [
            {
              id: '5h',
              label: '5h',
              used_percent: null,
              resets_at: '2026-12-25T12:48:00Z',
              status: 'rejected',
            },
          ],
        })}
        now={NOW}
      />,
    );

    const bar = screen.getByRole('progressbar', { name: '5h quota: Limit reached' });
    expect(bar).not.toHaveAttribute('aria-valuenow');
    expect(bar.firstElementChild).toHaveStyle({ width: '0%' });
    expect(bar.firstElementChild?.className).toContain('bg-rose-500');
    expect(screen.getByText('Limit reached')).toBeInTheDocument();
    expect(screen.getByText('Resets in 48m')).toBeInTheDocument();
  });

  it('escalates <=20% left to warning tone and 0% left to limited tone automatically', () => {
    expect(
      effectiveQuotaStatus(
        {
          id: '5h',
          label: '5h',
          used_percent: 80,
          resets_at: '2026-12-25T14:00:00Z',
          status: 'allowed',
        },
        NOW,
      ),
    ).toBe('warning');
    expect(
      effectiveQuotaStatus(
        {
          id: '5h',
          label: '5h',
          used_percent: 100,
          resets_at: '2026-12-25T14:00:00Z',
          status: 'allowed',
        },
        NOW,
      ),
    ).toBe('rejected');
  });

  it('automatically shows Reset and clears rejected styling when resets_at is in the past', () => {
    render(
      <SubscriptionQuotaBars
        snapshot={snapshot({
          windows: [
            {
              id: '5h',
              label: '5h',
              used_percent: 100,
              resets_at: '2026-12-25T11:55:00Z',
              status: 'rejected',
            },
          ],
        })}
        now={NOW}
      />,
    );

    const bar = screen.getByRole('progressbar', { name: '5h quota: Awaiting update' });
    expect(bar).not.toHaveAttribute('aria-valuenow');
    expect(screen.queryByText('0% left')).toBeNull();
    expect(bar.firstElementChild?.className).toContain('bg-emerald-500');
    expect(screen.getByText('Reset')).toBeInTheDocument();
  });

  it('never fills an unknown limit and excludes it and expired windows from a summary', () => {
    const current = snapshot();
    expect(quotaSummaryWindow(current, NOW)?.label).toBe('7d');
    current.windows[1].used_percent = null;
    expect(quotaSummaryWindow(current, NOW)?.label).toBe('5h');
    current.windows[0].resets_at = '2026-12-25T11:55:00Z';
    expect(quotaSummaryWindow(current, NOW)).toBeUndefined();
    render(<SubscriptionQuotaBars snapshot={current} now={NOW} />);
    const bar = screen.getByRole('progressbar', { name: '7d quota: Near limit' });
    expect(bar).not.toHaveAttribute('aria-valuenow');
    expect(bar.firstElementChild).toHaveStyle({ width: '0%' });
  });

  it('renders nothing when a snapshot has no windows', () => {
    const { container } = render(
      <SubscriptionQuotaBars snapshot={snapshot({ windows: [] })} now={NOW} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe('subscriptionQuotaFormat helpers', () => {
  it('clamps remaining percent and handles null/non-finite inputs', () => {
    expect(remainingQuotaPercent(28.4)).toBe(72);
    expect(remainingQuotaPercent(105)).toBe(0);
    expect(remainingQuotaPercent(-5)).toBe(100);
    expect(remainingQuotaPercent(null)).toBeNull();
  });

  it('formats reset countdowns and freshness across boundaries in en and zh-CN', async () => {
    await loadDictionary('zh-CN');
    const tZh = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
      translate('zh-CN', key, vars);

    expect(formatQuotaReset('2026-12-25T12:00:30Z', NOW, tEn, 'en')).toBe('Resets in <1m');
    expect(formatQuotaReset('2026-12-25T12:45:00Z', NOW, tEn, 'en')).toBe('Resets in 45m');
    expect(formatQuotaReset('2026-12-25T15:00:00Z', NOW, tEn, 'en')).toBe('Resets in 3h');
    expect(formatQuotaReset('2026-12-25T14:14:00Z', NOW, tZh, 'zh-CN')).toBe(
      '2 小时 14 分钟后重置',
    );
    expect(formatQuotaReset('2026-12-25T11:00:00Z', NOW, tZh, 'zh-CN')).toBe('已重置');

    expect(formatSnapshotUpdated('2026-12-25T11:59:40Z', NOW, tEn)).toBe('Updated just now');
    expect(formatSnapshotUpdated('2026-12-25T10:00:00Z', NOW, tEn)).toBe('Updated 2h ago');
    expect(formatSnapshotUpdated('2026-12-23T12:00:00Z', NOW, tEn)).toBe('Updated 2d ago');
    expect(formatSnapshotUpdated('2026-12-25T11:57:00Z', NOW, tZh)).toBe('3分钟前更新');
    expect(formatSnapshotUpdated('2026-12-15T12:00:00Z', NOW, tEn)).toBe('Updated 10d ago');
    expect(formatSnapshotUpdated('2026-12-25T13:00:00Z', NOW, tZh)).toBe('刚刚更新');
    expect(formatSnapshotUpdated('invalid', NOW, tEn)).toBeNull();
  });

  it('detects only active future rejected windows for cooldown labels', () => {
    const active = snapshot({
      windows: [
        {
          id: '5h',
          label: '5h',
          used_percent: 100,
          resets_at: '2026-12-25T12:30:00Z',
          status: 'rejected',
        },
        {
          id: '7d',
          label: '7d',
          used_percent: 100,
          resets_at: '2026-12-25T14:00:00Z',
          status: 'rejected',
        },
      ],
    });
    expect(activeCooldownWindow(active, NOW)?.id).toBe('7d');
    expect(formatCooldownLabel(active, tEn, 'en', NOW)).toBe('Limit reached · Resets in 2h');
    expect(formatComposerQuotaNotice(active, tEn, 'en', NOW)).toEqual({
      tone: 'error',
      tag: 'Limit reached · Resets in 2h',
      note: 'Limit reached (Resets in 2h).',
    });

    const low = snapshot({
      windows: [
        {
          id: '5h',
          label: '5h',
          used_percent: 85,
          resets_at: '2026-12-25T14:00:00Z',
          status: 'allowed',
        },
      ],
    });
    expect(formatComposerQuotaNotice(low, tEn, 'en', NOW)).toEqual({
      tone: 'warning',
      tag: '15% left',
      note: 'Low remaining quota (15% left).',
    });

    const healthy = snapshot({
      windows: [
        {
          id: '5h',
          label: '5h',
          used_percent: 40,
          resets_at: '2026-12-25T14:00:00Z',
          status: 'allowed',
        },
      ],
    });
    expect(formatComposerQuotaNotice(healthy, tEn, 'en', NOW)).toBeNull();

    const expired = snapshot({
      windows: [
        {
          id: '5h',
          label: '5h',
          used_percent: 100,
          resets_at: '2026-12-25T11:30:00Z',
          status: 'rejected',
        },
      ],
    });
    expect(activeCooldownWindow(expired, NOW)).toBeNull();
    expect(formatCooldownLabel(expired, tEn, 'en', NOW)).toBeNull();
    expect(formatComposerQuotaNotice(expired, tEn, 'en', NOW)).toBeNull();
  });
});
