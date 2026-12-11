// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// The admin console says its dates in its own language, never in the
// browser's: English pages in English, the pages that follow the
// administrator's language (People, provided models) in that language. Every
// test runs in a browser set to Chinese, whose own dates read 2026/12/10.

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { loadDictionary } from '@/lib/i18n/translate';
import { setBrowserLocale } from '@/test/browserLocale';
import { LanguageMenu } from '@/test/locale';

import { absoluteTime } from './hosts/compute-ui';
import { ProvidedConnectionCard } from './settings/ProvidedConnectionCard';
import SandboxArchiveSettingsCard from './settings/SandboxArchiveSettings';
import { providedConnection } from './settings/providedModelsTestFixtures';
import { sandboxArchiveSettings } from './settings/settingsTestFixtures';
import { AccountFacts, UserTable } from './users/UserTable';

// Noon UTC is the same calendar day in every time zone the tests may run in.
const NOON = '2026-12-10T12:00:00Z';
const ENGLISH_DAY = '12/10/2026';
const CHINESE_DAY = '2026/12/10';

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
  it("says a server's times in English", () => {
    expect(absoluteTime(NOON)).toMatch(/^12\/10\/2026, \d{1,2}:\d{2}:\d{2}\s[AP]M /);
  });

  it('says when the archive settings were saved in English', () => {
    render(
      <SandboxArchiveSettingsCard
        settings={sandboxArchiveSettings({ updated_at: NOON })}
        busy={false}
        onSave={vi.fn()}
      />,
    );
    expect(screen.getByText(/^Last saved /)).toHaveTextContent(`Last saved ${ENGLISH_DAY},`);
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

  it("says People's days in English, then in Chinese once it is chosen", () => {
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
    expect(screen.getAllByText(ENGLISH_DAY)).toHaveLength(2);
    expect(screen.getByText(`admin@example.test, ${ENGLISH_DAY}`)).toBeInTheDocument();

    chooseChinese();
    expect(screen.getAllByText(CHINESE_DAY)).toHaveLength(2);
    expect(screen.getByText(`admin@example.test，${CHINESE_DAY}`)).toBeInTheDocument();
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
    expect(screen.getByRole('alert')).toHaveTextContent(
      `The provider has refused the stored API key since ${ENGLISH_DAY},`,
    );

    chooseChinese();
    expect(screen.getByRole('alert')).toHaveTextContent(`服务商自 ${CHINESE_DAY} `);
  });
});
