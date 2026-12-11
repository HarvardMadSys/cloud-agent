// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';
import { APIError } from '@/lib/utils/errors';
import type { AgentDiffFile } from '../types';
import { loadWorkspaceGit } from '../workspace/workspaceGitCache';
import { GitPanel } from './GitPanel';
import { chooseOption } from '@/components/ui/__tests__/select';

// A recorded turn's panel reads nothing; a live one reads what a test answers.
vi.mock('../workspace/workspaceGitCache', () => ({ loadWorkspaceGit: vi.fn() }));

function diff(path: string, length: number): AgentDiffFile {
  return {
    path,
    add: length,
    del: 0,
    lines: Array.from({ length }, (_, index) => ({ marker: 'add', text: `+line ${index}` })),
  };
}

const LOCKFILE = diff('package-lock.json', 8001);
const YARN_LOCK = diff('yarn.lock', 4002);

function job(diffFileDetails: AgentDiffFile[]) {
  return {
    id: 'job',
    threadId: 'job',
    repo: 'owner/repository',
    baseSha: 'abcdef1',
    branch: 'agent/task',
    diffFileDetails,
    // The turn's recorded diff: there is no live workspace to read.
    workspaceGitAvailable: false,
  };
}

function diffRegion(path: string) {
  return screen.getByRole('region', { name: `Diff for ${path}` });
}

function drawnRows(path: string) {
  return diffRegion(path).querySelectorAll('code > span');
}

// Counts are written as the panel writes them, in whatever locale the run has.
const count = (value: number) => value.toLocaleString();
const note = (shown: number, total: number) =>
  `Diff limited to the first ${count(shown)} of ${count(total)} lines.`;
const MORE = `Show ${count(4000)} more lines`;

afterEach(() => {
  cleanup();
  vi.mocked(loadWorkspaceGit).mockReset();
});

describe('Git panel diff length', () => {
  it('draws the first 4,000 lines of a long diff and says how many it shows', () => {
    render(<GitPanel job={job([LOCKFILE])} active />);

    const rows = drawnRows('package-lock.json');
    expect(rows).toHaveLength(4000);
    expect(rows[3999]).toHaveTextContent('+line 3999');
    expect(screen.getByText(note(4000, 8001))).toBeInTheDocument();
    expect(screen.getByRole('button', { name: MORE })).toHaveAttribute('type', 'button');
  });

  it('draws 4,000 more lines on each request, then the rest, and offers no more', () => {
    render(<GitPanel job={job([LOCKFILE])} active />);

    fireEvent.click(screen.getByRole('button', { name: MORE }));
    expect(drawnRows('package-lock.json')).toHaveLength(8000);
    expect(screen.getByText(note(8000, 8001))).toBeInTheDocument();

    const rest = screen.getByRole('button', { name: `Show the remaining ${count(1)} line` });
    rest.focus();
    fireEvent.click(rest);
    const rows = drawnRows('package-lock.json');
    expect(rows).toHaveLength(8001);
    expect(rows[8000]).toHaveTextContent('+line 8000');
    expect(screen.queryByText(/Diff limited/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Show / })).not.toBeInTheDocument();
    // The button pressed is gone; the keyboard stays in the diff it drew.
    expect(diffRegion('package-lock.json')).toHaveFocus();
  });

  it('starts again from the first 4,000 lines when another file is chosen', () => {
    render(<GitPanel job={job([LOCKFILE, YARN_LOCK])} active />);
    fireEvent.click(screen.getByRole('button', { name: MORE }));
    expect(drawnRows('package-lock.json')).toHaveLength(8000);

    const picker = screen.getByRole('combobox', { name: 'Changed file' });
    chooseOption(picker, /^yarn\.lock /);
    expect(drawnRows('yarn.lock')).toHaveLength(4000);
    expect(screen.getByText(note(4000, 4002))).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: `Show the remaining ${count(2)} lines` }),
    ).toBeInTheDocument();

    chooseOption(picker, /^package-lock\.json /);
    expect(drawnRows('package-lock.json')).toHaveLength(4000);
    expect(screen.getByText(note(4000, 8001))).toBeInTheDocument();
  });

  it('keeps the lines asked for while the diff is unchanged, and starts again for a new one', () => {
    const files = [LOCKFILE];
    const view = render(<GitPanel job={job(files)} active />);
    fireEvent.click(screen.getByRole('button', { name: MORE }));

    // Drawn again around the same diff, as a streamed event redraws the page.
    view.rerender(<GitPanel job={job(files)} active />);
    expect(drawnRows('package-lock.json')).toHaveLength(8000);

    view.rerender(<GitPanel job={job([diff('package-lock.json', 9000)])} active />);
    expect(drawnRows('package-lock.json')).toHaveLength(4000);
    expect(screen.getByText(note(4000, 9000))).toBeInTheDocument();
  });
});

describe('Git panel in Chinese', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => localStorage.clear());

  it('names its views, its counts and the recorded state in Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <GitPanel job={job([YARN_LOCK])} active />
      </LocaleProvider>,
    );

    const views = await screen.findByRole('tablist', { name: 'Git 视图' });
    expect(
      within(views)
        .getAllByRole('tab')
        .map((tab) => tab.textContent),
    ).toEqual(['差异', '审查', '提交']);
    expect(screen.getByText('不可用')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '刷新' })).toBeInTheDocument();
    expect(screen.getAllByText('1 个改动文件')).not.toHaveLength(0);
    expect(
      screen.getByText(`差异只显示了 ${count(4002)} 行中的前 ${count(4000)} 行。`),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: `显示剩余的 ${count(2)} 行` })).toBeInTheDocument();

    fireEvent.click(within(views).getByRole('tab', { name: '审查' }));
    expect(screen.getByText('对比基准：abcdef1')).toBeInTheDocument();
    expect(screen.getByText('还没有 Pull Request。可以让 Agent 创建一个。')).toBeInTheDocument();

    fireEvent.click(within(views).getByRole('tab', { name: '提交' }));
    expect(screen.getByText('只有在线的工作区才有提交历史。')).toBeInTheDocument();
  });

  /** A live workspace's panel, in English, with a language menu to change it while open. */
  function renderLive() {
    const live = {
      id: 'job',
      threadId: 'job',
      repo: 'owner/repository',
      baseSha: 'abcdef1',
      branch: 'agent/task',
    };
    return render(
      <LocaleProvider>
        <LanguageMenu />
        <GitPanel job={live} active />
      </LocaleProvider>,
    );
  }

  // A change of language re-renders the panel from what it read. Reading the
  // workspace again brought "Refreshing…" back and cleared an error on screen.
  it('changes language without reading the workspace again', async () => {
    vi.mocked(loadWorkspaceGit).mockResolvedValue({
      available: true,
      revision: 'r1',
      branch: 'agent/task',
      changes: [],
      patch: '',
      commits: [],
    });
    renderLive();
    expect(await screen.findByRole('button', { name: 'Refresh' })).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(screen.getByRole('button', { name: '刷新' })).toBeEnabled();
    expect(loadWorkspaceGit).toHaveBeenCalledTimes(1);
  });

  it('words a failed read whose error came with no words of its own', async () => {
    // An error body without a message: the client's error has an empty one.
    vi.mocked(loadWorkspaceGit).mockRejectedValue(new APIError('UNKNOWN_ERROR', '', 500));
    renderLive();
    expect(await screen.findByText('Could not load Git workspace')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(screen.getByText('无法加载 Git 工作区')).toBeInTheDocument();
  });

  it('says a failed read again in the new language, without reading again', async () => {
    // Not an Error, so the panel words it.
    vi.mocked(loadWorkspaceGit).mockRejectedValue('offline');
    renderLive();
    expect(await screen.findByText('Could not load Git workspace')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(screen.getByText('无法加载 Git 工作区')).toBeInTheDocument();
    expect(loadWorkspaceGit).toHaveBeenCalledTimes(1);
  });
});
