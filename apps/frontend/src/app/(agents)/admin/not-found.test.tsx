// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import AdminMissingPage from './[...missing]/page';
import AdminNotFound from './not-found';

// The setup notice above the sections reads the settings; it has its own tests.
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: () => new Promise(() => {}),
}));

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('an admin address that matches no page', () => {
  it('hands every unknown admin address to the admin not-found page', () => {
    let digest: string | undefined;
    try {
      AdminMissingPage();
    } catch (error) {
      digest = (error as { digest?: string }).digest;
    }
    expect(digest).toBe('NEXT_HTTP_ERROR_FALLBACK;404');
  });

  it('says so, and in the title of the tab', async () => {
    render(<AdminNotFound />);
    expect(screen.getByText('Page not found')).toBeVisible();
    expect(screen.getByText(/^Nothing is at this address/)).toBeVisible();
    await waitFor(() => expect(document.title).toMatch(/^Page not found · Admin/));
  });

  it("says it in the administrator's language", async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <AdminNotFound />
      </LocaleProvider>,
    );
    expect(screen.getByText('未找到页面')).toBeVisible();
    await waitFor(() => expect(document.title).toMatch(/^未找到页面 · 管理后台/));
  });
});
