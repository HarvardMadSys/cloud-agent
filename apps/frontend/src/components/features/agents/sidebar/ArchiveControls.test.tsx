// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { ArchiveDeleteDialog } from './ArchiveControls';

function dialog(
  count: number,
  { skipped = 0, titles = [] as string[], scratch = [] as string[] } = {},
) {
  return (
    <ArchiveDeleteDialog
      count={count}
      skipped={skipped}
      scope="Task: Task a"
      titles={titles}
      scratchJobIds={scratch}
      busy={false}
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
    const one = screen.getByRole('dialog', { name: 'Permanently delete this task?' });
    expect(one).toHaveTextContent('restore this task,');
    expect(one).not.toHaveTextContent('these tasks');
    cleanup();
    render(dialog(2));
    const two = screen.getByRole('dialog', { name: 'Permanently delete 2 tasks?' });
    expect(two).toHaveTextContent('restore these tasks,');
  });

  it('says so in Chinese too', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(<LocaleProvider>{dialog(1)}</LocaleProvider>);
    const one = await screen.findByRole('dialog', { name: '永久删除这个任务？' });
    expect(one).toHaveTextContent('恢复这个任务，');
    expect(one).not.toHaveTextContent('这些任务');
  });

  it('warns that changes never pushed go with a task that has a repository', () => {
    const warning = /Changes that were not pushed to GitHub/;
    render(dialog(1));
    expect(screen.getByText(warning)).toBeInTheDocument();
    cleanup();
    render(dialog(2, { scratch: ['scratch-1'] }));
    expect(screen.getByText(warning)).toBeInTheDocument();
    cleanup();
    // Without a repository nothing can be pushed, and the dialog says so in its own words.
    render(dialog(2, { scratch: ['scratch-1', 'scratch-2'] }));
    expect(screen.queryByText(warning)).not.toBeInTheDocument();
    cleanup();
    render(dialog(0));
    expect(screen.queryByText(warning)).not.toBeInTheDocument();
  });

  it('counts one session preparing a fork, and one more unlisted, in the singular', () => {
    const listed = ['Task a', 'Task b'];
    render(dialog(3, { skipped: 1, titles: listed }));
    expect(screen.getByText('1 task preparing a fork is excluded.')).toBeInTheDocument();
    expect(screen.getByText('And 1 more task')).toBeInTheDocument();
    cleanup();
    render(dialog(4, { skipped: 2, titles: listed }));
    expect(screen.getByText('2 tasks preparing a fork are excluded.')).toBeInTheDocument();
    expect(screen.getByText('And 2 more tasks')).toBeInTheDocument();
  });
});
