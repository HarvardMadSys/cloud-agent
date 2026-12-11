// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { ArchiveDeleteDialog } from './ArchiveControls';

function dialog(count: number, { skipped = 0, titles = [] as string[] } = {}) {
  return (
    <ArchiveDeleteDialog
      count={count}
      skipped={skipped}
      scope="Session: Task a"
      titles={titles}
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

  it('counts one session preparing a fork, and one more unlisted, in the singular', () => {
    const listed = ['Task a', 'Task b'];
    render(dialog(3, { skipped: 1, titles: listed }));
    expect(screen.getByText('1 session preparing a fork is excluded.')).toBeInTheDocument();
    expect(screen.getByText('And 1 more session')).toBeInTheDocument();
    cleanup();
    render(dialog(4, { skipped: 2, titles: listed }));
    expect(screen.getByText('2 sessions preparing a fork are excluded.')).toBeInTheDocument();
    expect(screen.getByText('And 2 more sessions')).toBeInTheDocument();
  });

  it('counts them in Chinese as before', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>{dialog(3, { skipped: 1, titles: ['Task a', 'Task b'] })}</LocaleProvider>,
    );
    expect(await screen.findByText('已排除 1 个正在准备 Fork 的会话。')).toBeInTheDocument();
    expect(screen.getByText('另有 1 个会话')).toBeInTheDocument();
  });
});
