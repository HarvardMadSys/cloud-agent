// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { ArchiveDeleteDialog } from './ArchiveControls';

function dialog(count: number) {
  return (
    <ArchiveDeleteDialog
      count={count}
      skipped={0}
      scope="Session: Task a"
      titles={[]}
      busy={false}
      limitExceeded={false}
      error={null}
      onCancel={vi.fn()}
      onConfirm={vi.fn()}
    />
  );
}

beforeAll(() => loadDictionary('zh-CN'));
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('ArchiveDeleteDialog', () => {
  it('speaks of the one session it deletes, and of several in the plural', () => {
    render(dialog(1));
    const one = screen.getByRole('dialog', { name: 'Permanently delete this session?' });
    expect(one).toHaveTextContent('restore this session,');
    expect(one).not.toHaveTextContent('these sessions');
    cleanup();
    render(dialog(2));
    const two = screen.getByRole('dialog', { name: 'Permanently delete 2 sessions?' });
    expect(two).toHaveTextContent('restore these sessions,');
  });

  it('says so in Chinese too', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(<LocaleProvider>{dialog(1)}</LocaleProvider>);
    const one = await screen.findByRole('dialog', { name: '永久删除这个会话？' });
    expect(one).toHaveTextContent('恢复这个会话，');
    expect(one).not.toHaveTextContent('这些会话');
  });
});
