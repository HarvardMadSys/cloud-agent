// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { setBrowserNumberLocale } from '@/test/browserNumberLocale';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';
import { APIError } from '@/lib/utils/errors';
import { toDiffFileDetails } from '../adapt/diff';
import type { AgentDiffFile } from '../types';
import { loadWorkspaceGit } from '../workspace/workspaceGitCache';
import { GitPanel } from './GitPanel';
import { chooseOption } from '@/components/ui/__tests__/select';
import { expectReady } from '@/test/heldRequest';

// A recorded turn's panel reads nothing.
vi.mock('../workspace/workspaceGitCache', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../workspace/workspaceGitCache')>()),
  loadWorkspaceGit: vi.fn(),
}));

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
  it('draws the first 4,000 lines of a long diff and says so, then 4,000 more on each request, then the rest, and offers no more', () => {
    render(<GitPanel job={job([LOCKFILE])} active />);

    const first = drawnRows('package-lock.json');
    expect(first).toHaveLength(4000);
    expect(first[3999]).toHaveTextContent('+line 3999');
    expect(screen.getByText(note(4000, 8001))).toBeInTheDocument();
    expect(screen.getByRole('button', { name: MORE })).toHaveAttribute('type', 'button');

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
    expect(diffRegion('package-lock.json')).toHaveFocus();
  });

  it('writes its counts in the app’s language, not the browser’s', () => {
    setBrowserNumberLocale('de-DE');
    render(<GitPanel job={job([LOCKFILE])} active />);
    expect(screen.getByText('Diff limited to the first 4,000 of 8,001 lines.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show 4,000 more lines' }));
    expect(screen.getByRole('button', { name: 'Show the remaining 1 line' })).toBeInTheDocument();
  });

  it('draws each stacked file from its own first 4,000 lines, and more of one leaves the other as it was', () => {
    render(<GitPanel job={job([LOCKFILE, YARN_LOCK])} active />);
    expect(drawnRows('package-lock.json')).toHaveLength(4000);
    expect(drawnRows('yarn.lock')).toHaveLength(4000);
    expect(screen.getByText(note(4000, 8001))).toBeInTheDocument();
    expect(screen.getByText(note(4000, 4002))).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: MORE }));
    expect(drawnRows('package-lock.json')).toHaveLength(8000);
    expect(drawnRows('yarn.lock')).toHaveLength(4000);

    fireEvent.click(screen.getByRole('button', { name: `Show the remaining ${count(2)} lines` }));
    expect(drawnRows('yarn.lock')).toHaveLength(4002);
    expect(drawnRows('package-lock.json')).toHaveLength(8000);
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

describe('Git panel file stack', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    // jsdom lays nothing out, so it has no scrollIntoView of its own.
    delete (Element.prototype as Partial<Element>).scrollIntoView;
  });

  it('lists every file for jumping, and a jump brings the file into view and gives its name focus', async () => {
    const scrolled: Element[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
    render(<GitPanel job={job([LOCKFILE, YARN_LOCK])} active />);

    const list = screen.getByRole('navigation', { name: 'Changed files' });
    fireEvent.click(within(list).getByRole('button', { name: /^yarn\.lock/ }));
    const yarn = screen.getByRole('heading', { name: 'yarn.lock' });
    await waitFor(() => expect(yarn).toHaveFocus());
    expect(scrolled.at(-1)).toContainElement(yarn);
    expect(scrolled.at(-1)).toContainElement(diffRegion('yarn.lock'));

    const picker = screen.getByRole('combobox', { name: 'Jump to a file' });
    chooseOption(picker, /^package-lock\.json /);
    const lockfile = screen.getByRole('heading', { name: 'package-lock.json' });
    await waitFor(() => expect(lockfile).toHaveFocus());
    expect(scrolled.at(-1)).toContainElement(lockfile);
    expect(picker).toHaveTextContent('Jump to a file');
  });

  it('draws a file only once its place comes near the visible part of the panel', () => {
    const observed = new Map<Element, IntersectionObserverCallback>();
    const roots: (Element | Document | null | undefined)[] = [];
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(
          private readonly callback: IntersectionObserverCallback,
          options?: IntersectionObserverInit,
        ) {
          roots.push(options?.root);
        }
        observe(target: Element) {
          observed.set(target, this.callback);
        }
        disconnect() {}
      },
    );
    render(
      <div data-testid="scroller" style={{ overflowY: 'auto' }}>
        <GitPanel job={job([LOCKFILE, YARN_LOCK])} active />
      </div>,
    );
    expect(screen.getAllByRole('heading').map((heading) => heading.textContent)).toEqual([
      'package-lock.json',
      'yarn.lock',
    ]);
    expect(screen.queryByRole('region', { name: /^Diff for / })).not.toBeInTheDocument();
    // Measured against the panel's own scroll, not the window's.
    expect(roots).toEqual([screen.getByTestId('scroller'), screen.getByTestId('scroller')]);

    const [lockfile, yarn] = [...observed.keys()];
    act(() => {
      observed.get(yarn)!(
        [{ isIntersecting: true, target: yarn } as unknown as IntersectionObserverEntry],
        {} as IntersectionObserver,
      );
    });

    expect(drawnRows('yarn.lock')).toHaveLength(4000);
    expect(screen.queryByRole('region', { name: 'Diff for package-lock.json' })).toBeNull();
    expect(lockfile).toContainElement(screen.getByRole('heading', { name: 'package-lock.json' }));
  });
});

describe('Git panel diff headers', () => {
  const ADDED = [
    'diff --git a/notes.md b/notes.md',
    'new file mode 100644',
    'index 0000000..3b18e51',
    '--- /dev/null',
    '+++ b/notes.md',
    '@@ -0,0 +1 @@',
    '+# Notes',
  ];
  const RENAMED = [
    'diff --git a/old.md b/new.md',
    'similarity index 100%',
    'rename from old.md',
    'rename to new.md',
  ];

  afterEach(() => localStorage.clear());

  it('draws a diff from its hunks and says what the headers said', () => {
    render(<GitPanel job={job(toDiffFileDetails(ADDED.join('\n')))} active />);

    const region = diffRegion('notes.md');
    expect(Array.from(region.querySelectorAll('code > span'), (row) => row.textContent)).toEqual([
      '@@ -0,0 +1 @@',
      '+# Notes',
    ]);
    for (const header of ['new file mode', 'index 0000000', '--- /dev/null', '+++ b/notes.md'])
      expect(screen.queryByText(header, { exact: false })).not.toBeInTheDocument();
    expect(screen.getByText('Added')).toBeInTheDocument();
  });

  it('says a renamed file has no lines to show, rather than drawing an empty diff', () => {
    render(<GitPanel job={job(toDiffFileDetails(RENAMED.join('\n')))} active />);

    expect(screen.getByText('Renamed from old.md')).toBeInTheDocument();
    expect(screen.getByText('No lines changed.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Diff for new.md' })).not.toBeInTheDocument();
    expect(screen.queryByText(/similarity index|rename (from|to)/)).not.toBeInTheDocument();
  });

  it('names what the headers said in Chinese', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <GitPanel job={job(toDiffFileDetails([...ADDED, ...RENAMED].join('\n')))} active />
      </LocaleProvider>,
    );

    expect(await screen.findByText('新增')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: '跳转到文件' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: '改动的文件' })).toBeInTheDocument();
    expect(screen.getByText('重命名自 old.md')).toBeInTheDocument();
    expect(screen.getByText('没有改动的行。')).toBeInTheDocument();
  });
});

describe('Git panel in Chinese', () => {
  // Loaded first: these tests read Chinese synchronously.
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
    expect(screen.getByText('工作区未就绪')).toBeInTheDocument();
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

  // Reading the workspace again brought "Refreshing…" back and cleared an error on screen.
  it('changes language without reading the workspace again', async () => {
    vi.mocked(loadWorkspaceGit).mockResolvedValue({
      available: true,
      revision: 'r1',
      branch: 'agent/task',
      changes: [],
      change_count: 0,
      patch: '',
      commits: [],
      left_out: [],
    });
    renderLive();
    expectReady(await screen.findByRole('button', { name: 'Refresh' }));

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expectReady(screen.getByRole('button', { name: '刷新' }));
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
});
