// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { ThreadHistoryButton } from './ThreadHistoryButton';
import type { ThreadHistoryControl } from '@/components/features/agents/reading/useThreadHistory';
import { expectReady } from '@/test/heldRequest';

function history(overrides: Partial<ThreadHistoryControl> = {}): ThreadHistoryControl {
  return { hasOlder: true, loading: false, error: null, loadOlder: vi.fn(), ...overrides };
}

function view(control: ThreadHistoryControl) {
  return render(
    <LocaleProvider>
      <ThreadHistoryButton history={control} />
    </LocaleProvider>,
  );
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

it('offers older history and says why it did not load, in English', () => {
  view(history({ error: { key: 'transcript.olderFailed' } }));
  expectReady(screen.getByRole('button', { name: 'Load older history' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Could not load older history');
});

it('says the same in Chinese, and the service’s own words as they are', async () => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  const { rerender } = view(history({ error: { key: 'transcript.olderFailed' } }));
  expectReady(await screen.findByRole('button', { name: '加载更早的对话记录' }));
  expect(screen.getByRole('alert')).toHaveTextContent('无法加载更早的对话记录');
  rerender(
    <LocaleProvider>
      <ThreadHistoryButton
        history={history({ loading: true, error: { text: 'This history was deleted.' } })}
      />
    </LocaleProvider>,
  );
  expect(screen.getByRole('button', { name: '正在加载对话记录…' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  expect(screen.getByRole('alert')).toHaveTextContent('This history was deleted.');
});

it('shows nothing when there is no older history', () => {
  const { container } = view(history({ hasOlder: false }));
  expect(container).toBeEmptyDOMElement();
});
