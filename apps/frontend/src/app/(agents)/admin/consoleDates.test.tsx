// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Every test runs in a browser set to Chinese, whose own dates read 2026/12/10, and in New York,
// five hours behind UTC in December.

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { dateTime, timeTitle, utcTime } from '@/components/features/admin/dates';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { loadDictionary } from '@/lib/i18n/translate';
import { setBrowserLocale } from '@/test/browserLocale';
import { LanguageMenu } from '@/test/locale';
import { inTimeZone } from '@/test/timeZone';

import * as models from '@/lib/api/adminOperatorModels';

import { ConnectionSection } from './models/ConnectionSection';
import { providedConnection } from './models/modelsTestFixtures';
import { ago } from './shared';
import * as measured from './shared';
import { Time, TimeWithUtc } from './Time';
import { AccountFacts } from './users/AccountFacts';
import { AccountHistory } from './users/AccountHistory';
import { defaultRunningTurns } from '@/test/accounts';

const NOON = '2026-12-10T12:00:00Z';
// The same instant in New York, then in UTC.
const ENGLISH_LOCAL = '10 Dec 2026, 07:00';
const ENGLISH_HOVER = '10 Dec 2026, 07:00:00 EST\n10 Dec 2026, 12:00:00 UTC';
const CHINESE_HOVER = '2026年12月10日 07:00:00 GMT-5\n2026年12月10日 12:00:00 UTC';

inTimeZone('America/New_York');

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  setBrowserLocale('zh-CN');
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
  it('says a time in English and local time, with its seconds, its zone and UTC on hover', () => {
    expect(dateTime(NOON)).toBe(ENGLISH_LOCAL);
    expect(utcTime(NOON)).toBe('10 Dec 2026, 12:00 UTC');
    expect(timeTitle(NOON)).toBe(ENGLISH_HOVER);

    render(<Time value={NOON} />);
    const time = screen.getByText(ENGLISH_LOCAL);
    expect(time.tagName).toBe('TIME');
    expect(time).toHaveAttribute('dateTime', NOON);
    expect(time).toHaveAttribute('title', ENGLISH_HOVER);
  });

  it('keeps an age short, with its exact local time and UTC on hover', () => {
    render(<Time value={NOON}>{ago(NOON, Date.parse('2026-12-11T09:00:00Z'))}</Time>);
    expect(screen.getByText('21h ago')).toHaveAttribute('title', ENGLISH_HOVER);
  });

  it('says a day past a week in local days, not UTC ones', () => {
    // 1:00 UTC on the 2nd is still the 1st in New York.
    expect(ago('2026-12-02T01:00:00Z', Date.parse(NOON))).toBe('1 Dec');
    // Of another year too, until it is half a year ago.
    const january = Date.parse('2027-01-05T17:00:00Z');
    expect(ago('2026-12-20T17:00:00Z', january)).toBe('20 Dec');
    expect(ago('2026-06-20T17:00:00Z', january)).toBe('20 Jun 2026');
  });

  it('prints UTC below the local time in a details view, where no hover is needed', () => {
    render(<TimeWithUtc value={NOON} />);
    const local = screen.getByText(ENGLISH_LOCAL);
    expect(local).toHaveAttribute('title', ENGLISH_HOVER);
    // Those who cannot hover read the UTC time as text.
    const utc = screen.getByText('10 Dec 2026, 12:00 UTC');
    expect(utc).not.toHaveAttribute('title');
    expect(utc.previousElementSibling).toBe(local);
    cleanup();

    render(<TimeWithUtc value={null} />);
    expect(screen.getByText('Unavailable')).not.toHaveAttribute('title');
    expect(screen.queryByText(/UTC/)).not.toBeInTheDocument();
  });

  it('has the seconds where they are asked for, and in Measurements unless they are not', () => {
    const local = '10 Dec 2026, 07:00:00';
    const utc = '10 Dec 2026, 12:00:00 UTC';
    render(<TimeWithUtc value={NOON} seconds />);
    expect(screen.getByText(local).nextElementSibling).toHaveTextContent(utc);
    cleanup();

    render(<measured.TimeWithUtc value={NOON} />);
    expect(screen.getByText(local).nextElementSibling).toHaveTextContent(utc);
    expect(measured.dateTime(NOON)).toBe(local);
    expect(measured.dateTime(NOON, { form: 'time' })).toBe('07:00');
  });

  it('says what it cannot read, with nothing to hover', () => {
    render(<Time value="not a time" fallback="Not observed" />);
    expect(screen.getByText('Not observed')).not.toHaveAttribute('title');
    expect(timeTitle(null)).toBeUndefined();
    expect(dateTime(undefined)).toBe('Unavailable');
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
    running_turns: defaultRunningTurns,
    last_login_at: NOON,
  };

  it("says a user's days in English, then in Chinese once it is chosen, the time on hover", () => {
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AccountFacts account={account} />
        <AccountHistory account={account} />
      </LocaleProvider>,
    );
    // Joined, applied and decided; the last sign-in has its hour as well.
    const days = screen.getAllByText(/^10 Dec( 2026)?(, 07:00)?$/);
    expect(days).toHaveLength(4);
    for (const day of days) {
      expect(day).toHaveAttribute('title', ENGLISH_HOVER);
    }
    expect(screen.getByText(/admin@example\.test$/)).toBeInTheDocument();

    chooseChinese();
    const chineseDays = screen.getAllByText(/^(2026年)?12月10日( 07:00)?$/);
    expect(chineseDays).toHaveLength(4);
    for (const day of chineseDays) {
      expect(day).toHaveAttribute('title', CHINESE_HOVER);
    }
  });

  it("says since when a provided key is refused in the administrator's language", () => {
    vi.spyOn(models, 'getOperatorModelUsage').mockReturnValue(new Promise(() => {}));
    render(
      <LocaleProvider>
        <LanguageMenu />
        <ConnectionSection
          connection={providedConnection({ key_refused_at: NOON })}
          featureOff={false}
          onEdit={vi.fn()}
          onChange={vi.fn()}
          onDelete={vi.fn()}
          onAccessDenied={vi.fn()}
        />
      </LocaleProvider>,
    );
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent(
      'The provider has refused the stored API key since 10 Dec 2026, 07:00.',
    );
    expect(alert).toHaveAttribute('title', ENGLISH_HOVER);

    chooseChinese();
    expect(screen.getByRole('alert')).toHaveTextContent('服务商自 2026年12月10日 07:00 起');
    expect(screen.getByRole('alert')).toHaveAttribute('title', CHINESE_HOVER);
  });
});

describe('for a viewer whose time is UTC', () => {
  inTimeZone('UTC');

  it('prints the one time once', () => {
    render(<TimeWithUtc value={NOON} />);
    expect(screen.getAllByText(/10 Dec 2026, 12:00/)).toHaveLength(1);
  });
});
