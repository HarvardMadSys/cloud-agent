// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// The admin console says its dates in its own language, never in the
// browser's: English pages in English, the pages that follow the
// administrator's language (People, provided models) in that language. Every
// test runs in a browser set to Chinese, whose own dates read 2026/12/10.
//
// Its times are the viewer's local times, with the zone named, and hovering
// one shows the exact local time and the same instant in UTC. The tests run in
// New York, five hours behind UTC in December.

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';
import { loadDictionary } from '@/lib/i18n/translate';
import { setBrowserLocale } from '@/test/browserLocale';
import { LanguageMenu } from '@/test/locale';
import { inTimeZone } from '@/test/timeZone';

import AutoscalingStatus from './hosts/AutoscalingStatus';
import { ProvidedConnectionCard } from './settings/ProvidedConnectionCard';
import SandboxArchiveSettingsCard from './settings/SandboxArchiveSettings';
import { providedConnection } from './settings/providedModelsTestFixtures';
import { sandboxArchiveSettings } from './settings/settingsTestFixtures';
import { ago, dateTime, Time, timeTitle, TimeWithUtc } from './shared';
import { AccountFacts, UserTable } from './users/UserTable';

// Noon UTC is the same calendar day in every time zone the tests may run in.
const NOON = '2026-12-10T12:00:00Z';
const ENGLISH_DAY = '12/10/2026';
const CHINESE_DAY = '2026/12/10';
// The same instant in New York, then in UTC.
const ENGLISH_LOCAL = /^Dec 10, 2026, 7:00:00\sAM EST$/;
const ENGLISH_HOVER = /^Dec 10, 2026, 7:00:00\sAM EST\nDec 10, 2026, 12:00:00\sPM UTC$/;
const CHINESE_HOVER = /^2026年12月10日 GMT-5 07:00:00\n2026年12月10日 UTC 12:00:00$/;

inTimeZone('America/New_York');

beforeAll(async () => {
  // Chinese loads on demand, and these tests read it synchronously.
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  setBrowserLocale('zh-CN');
  // The language chosen in one test is remembered; each starts in English.
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function chooseChinese() {
  fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
}

describe('an English page', () => {
  it('says a time in English and local time, its zone named, with UTC on hover', () => {
    expect(dateTime(NOON)).toMatch(ENGLISH_LOCAL);
    expect(dateTime(NOON, { utc: true })).toMatch(/^Dec 10, 2026, 12:00:00\sPM UTC$/);
    expect(dateTime(NOON, { form: 'short' })).toMatch(/^Dec 10, 7:00\sAM EST$/);
    expect(timeTitle(NOON)).toMatch(ENGLISH_HOVER);

    render(<Time value={NOON} />);
    const time = screen.getByText(ENGLISH_LOCAL);
    expect(time.tagName).toBe('TIME');
    expect(time).toHaveAttribute('dateTime', NOON);
    expect(time).toHaveAttribute('title', expect.stringMatching(ENGLISH_HOVER));
  });

  it('keeps a relative time short, with its exact local time and UTC on hover', () => {
    render(<Time value={NOON}>{ago(NOON, Date.parse('2026-12-11T09:00:00Z'))}</Time>);
    expect(screen.getByText('21h ago')).toHaveAttribute(
      'title',
      expect.stringMatching(ENGLISH_HOVER),
    );
  });

  it('says a day past a week in local days, not UTC ones', () => {
    // 1:00 UTC on the 2nd is still the 1st in New York.
    expect(ago('2026-12-02T01:00:00Z', Date.parse(NOON))).toBe('Dec 1');
  });

  it('prints UTC below the local time in a details view, where no hover is needed', () => {
    render(<TimeWithUtc value={NOON} />);
    const local = screen.getByText(ENGLISH_LOCAL);
    expect(local).toHaveAttribute('title', expect.stringMatching(ENGLISH_HOVER));
    // Touch, keyboard and screen-reader users have no hover: the UTC reading is text.
    const utc = screen.getByText(/^Dec 10, 2026, 12:00:00\sPM UTC$/);
    expect(utc).not.toHaveAttribute('title');
    expect(utc.previousElementSibling).toBe(local);
    cleanup();

    render(<TimeWithUtc value={null} />);
    expect(screen.getByText('Unavailable')).not.toHaveAttribute('title');
    expect(screen.queryByText(/UTC/)).not.toBeInTheDocument();
  });

  it('says what it cannot read, with nothing to hover', () => {
    render(<Time value="not a time" fallback="Not observed" />);
    expect(screen.getByText('Not observed')).not.toHaveAttribute('title');
    expect(timeTitle(null)).toBeUndefined();
    expect(dateTime(undefined)).toBe('Unavailable');
  });

  it("says the autoscaling pool's times in the viewer's zone, as every other page does", () => {
    const snapshot = {
      runtime: {
        observed_at: NOON,
        queue_pressure: 2,
        pressure_since: NOON,
        last_decision: { action: 'scale up' },
        last_decision_at: NOON,
        cooldown_until: NOON,
      },
      members: [],
    } as unknown as CloudLabAutoscalingSnapshot;
    render(
      <AutoscalingStatus
        snapshot={snapshot}
        counts={{ ready: 1, provisioning: 0, retiring: 0 }}
        slots={2}
        blockedReasons={[]}
      />,
    );
    const status = screen.getByRole('region', { name: 'Auto-scaling status' });
    const times = within(status).getAllByText(ENGLISH_LOCAL);
    expect(times).toHaveLength(4);
    for (const time of times) {
      expect(time).toHaveAttribute('title', expect.stringMatching(ENGLISH_HOVER));
    }
  });

  it('says when the archive settings were saved in English, in local time with the zone', () => {
    render(
      <SandboxArchiveSettingsCard
        settings={sandboxArchiveSettings({ updated_at: NOON })}
        busy={false}
        onSave={vi.fn()}
      />,
    );
    expect(screen.getByText(/^Last saved/)).toHaveTextContent(
      /^Last saved Dec 10, 2026, 7:00:00\sAM EST$/,
    );
    expect(screen.getByText(ENGLISH_LOCAL)).toHaveAttribute(
      'title',
      expect.stringMatching(ENGLISH_HOVER),
    );
  });
});

describe("a page in the administrator's language", () => {
  const account: AccountEntry = {
    id: 'reviewed-user',
    email: 'user@example.test',
    email_verified: true,
    status: 'active',
    is_admin: false,
    reviewed_by: 'admin@example.test',
    waitlist: {
      status: 'approved',
      purpose: 'Research project',
      review_reason: null,
      version: 2,
      submitted_at: NOON,
      reviewed_at: NOON,
    },
    created_at: NOON,
    last_login_at: NOON,
  };

  it("says People's days in English, then in Chinese once it is chosen, the time on hover", () => {
    render(
      <LocaleProvider>
        <LanguageMenu />
        <UserTable
          accounts={[account]}
          openId={null}
          density="comfortable"
          onToggle={vi.fn()}
          detail={() => null}
        />
        <AccountFacts account={account} />
      </LocaleProvider>,
    );
    const days = screen.getAllByText(ENGLISH_DAY);
    expect(days).toHaveLength(2);
    for (const day of days) {
      expect(day).toHaveAttribute('title', expect.stringMatching(ENGLISH_HOVER));
    }
    expect(screen.getByText(`admin@example.test, ${ENGLISH_DAY}`)).toHaveAttribute(
      'title',
      expect.stringMatching(ENGLISH_HOVER),
    );

    chooseChinese();
    const chineseDays = screen.getAllByText(CHINESE_DAY);
    expect(chineseDays).toHaveLength(2);
    for (const day of chineseDays) {
      expect(day).toHaveAttribute('title', expect.stringMatching(CHINESE_HOVER));
    }
    expect(screen.getByText(`admin@example.test，${CHINESE_DAY}`)).toHaveAttribute(
      'title',
      expect.stringMatching(CHINESE_HOVER),
    );
  });

  it("says since when a provided key is refused in the administrator's language", () => {
    render(
      <LocaleProvider>
        <LanguageMenu />
        <ProvidedConnectionCard
          connection={providedConnection({ key_refused_at: NOON })}
          featureOff={false}
          locked={false}
          onEdit={vi.fn()}
          onChange={vi.fn()}
          onDelete={vi.fn()}
        />
      </LocaleProvider>,
    );
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent(
      /The provider has refused the stored API key since Dec 10, 2026, 7:00:00\sAM EST\./,
    );
    expect(alert).toHaveAttribute('title', expect.stringMatching(ENGLISH_HOVER));

    chooseChinese();
    expect(screen.getByRole('alert')).toHaveTextContent(
      '服务商自 2026年12月10日 GMT-5 07:00:00 起',
    );
    expect(screen.getByRole('alert')).toHaveAttribute(
      'title',
      expect.stringMatching(CHINESE_HOVER),
    );
  });
});
