// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { downloadAgentWorkspace } from '@/lib/api/agents';
import { loadDictionary, translate } from '@/lib/i18n/translate';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';

import { projectLabel, projectTitle } from '../sidebar/conversations';
import { OutcomeCard } from '../job-detail/RunOutcome';
import { WorkspaceDownloadButton } from './TemporaryWorkspace';
import type { AgentJob } from '../types';
import { soleTurnConversationState } from '@/test/conversationState';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';

vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  const t = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
    translate('en', key, vars);
  return { useT: () => t, useLocale: () => ({ t, locale: 'en' }) };
});

vi.mock('@/lib/api/agents', () => ({ downloadAgentWorkspace: vi.fn() }));

function job(overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'ajob_1',
    threadId: 'ajob_1',
    turnNo: 1,
    title: 'Plot the survey results',
    prompt: 'Plot the survey results',
    state: 'done',
    conversationState: soleTurnConversationState(overrides.state ?? 'done'),
    repo: TEMPORARY_WORKSPACE,
    baseSha: '77bbec2',
    branch: '',
    runtime: 'claude-code',
    model: 'qwen-test',
    // A turn that ran: a host made the chat's sandbox, which keeps its files.
    sandboxId: 'asbx_1',
    attempts: [{ no: 1, status: 'finished' }],
    events: [],
    diffFiles: [],
    ...overrides,
  };
}

function captureDownloads() {
  const saved: { href: string; download: string; attached: boolean }[] = [];
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    saved.push({ href: this.href, download: this.download, attached: this.isConnected });
  });
  return { saved, click };
}

describe('WorkspaceDownloadButton', () => {
  const created = vi.fn(() => 'blob:workspace');
  const revoked = vi.fn();

  beforeEach(() => {
    vi.mocked(downloadAgentWorkspace).mockReset();
    created.mockClear();
    revoked.mockClear();
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: revoked });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('saves the whole workspace under the name the server gave it', async () => {
    const finish = held<{ blob: Blob; filename: string }>();
    vi.mocked(downloadAgentWorkspace).mockReturnValue(finish.promise);
    const { saved } = captureDownloads();
    const timers = vi.spyOn(window, 'setTimeout');
    render(<WorkspaceDownloadButton jobId="ajob_1" />);

    press(screen.getByRole('button', { name: 'Download workspace' }));

    const pending = screen.getByRole('button', { name: 'Preparing download…' });
    expectWaiting(pending);
    expect(pending).toHaveAttribute('aria-busy', 'true');
    expect(downloadAgentWorkspace).toHaveBeenCalledExactlyOnceWith('ajob_1');

    const blob = new Blob(['archive']);
    await finish.answer({ blob, filename: 'Plot the survey results.tar.gz' });

    expect(created).toHaveBeenCalledWith(blob);
    expect(saved).toEqual([
      { href: 'blob:workspace', download: 'Plot the survey results.tar.gz', attached: true },
    ]);
    expect(document.querySelector('a[download]')).toBeNull();
    expectReady(screen.getByRole('button', { name: 'Download workspace' }));
    // Released later, once the browser has certainly taken the bytes.
    expect(revoked).not.toHaveBeenCalled();
    const release = timers.mock.calls.find(([, delay]) => delay === 60_000)?.[0];
    expect(release).toBeTypeOf('function');
    (release as () => void)();
    expect(revoked).toHaveBeenCalledWith('blob:workspace');
  });

  it('says why a download was refused, beside the button', async () => {
    vi.mocked(downloadAgentWorkspace).mockRejectedValue(
      new Error('The workspace is larger than this server’s 1024 MiB download limit.'),
    );
    const { click } = captureDownloads();
    render(<WorkspaceDownloadButton jobId="ajob_1" />);

    fireEvent.click(screen.getByRole('button', { name: 'Download workspace' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not download the workspace. The workspace is larger than this server’s 1024 MiB download limit.',
    );
    expectReady(screen.getByRole('button', { name: 'Download workspace' }));
    expect(click).not.toHaveBeenCalled();
  });
});

describe('a temporary workspace where a repository would be', () => {
  afterEach(() => cleanup());

  it('offers the download where a pull request would be, even with no changes listed', async () => {
    render(<OutcomeCard job={job()} onOpenDiff={() => {}} />);

    expect(screen.getByRole('button', { name: 'Download workspace' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Open PR' })).not.toBeInTheDocument();
  });

  it('keeps its word while the download is prepared, and says under the row why one failed', async () => {
    const finish = held<{ blob: Blob; filename: string }>();
    vi.mocked(downloadAgentWorkspace).mockReturnValue(finish.promise);
    render(<OutcomeCard job={job()} onOpenDiff={() => {}} />);
    const download = screen.getByRole('button', { name: 'Download workspace' });
    expect(download).toHaveTextContent(/^Download$/);

    press(download);
    expect(download).toHaveAccessibleName('Preparing download…');
    expect(download).toHaveTextContent(/^Download$/);
    expectWaiting(download);
    expect(download).toHaveAttribute('aria-busy', 'true');

    await finish.refuse(new Error('The workspace is too large.'));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not download the workspace. The workspace is too large.',
    );
    expect(screen.getByRole('alert')).toHaveClass('order-last', 'basis-full');
    expect(download).toHaveFocus();
    expect(download).toHaveAttribute('aria-disabled', 'false');
  });

  it('keeps the download for a run that failed, whose files are still there', async () => {
    render(<OutcomeCard job={job({ state: 'failed' })} onOpenDiff={() => {}} />);

    await waitFor(() => expect(screen.getByText('Run failed')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Download workspace' })).toBeInTheDocument();
  });

  it('shows a repository conversation’s outcome as before', () => {
    const { container } = render(
      <OutcomeCard job={job({ repo: 'owner/repository' })} onOpenDiff={() => {}} />,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('is named, not shown as a key, in the sidebar and its tooltips', () => {
    const t = (key: Parameters<typeof translate>[1]) => translate('en', key);

    expect(projectLabel(TEMPORARY_WORKSPACE, t)).toBe('Scratch');
    expect(projectTitle(TEMPORARY_WORKSPACE, t)).toBe('Scratch');
    expect(projectLabel('owner/repository', t)).toBe('repository');
    expect(projectTitle('owner/repository', t)).toBe('owner/repository');
  });

  // The sidebar, the new-task picker, project memory and the context insights
  // name a task's place with one noun, and the place without a repository
  // with one name, in each language.
  it('has one name in the sidebar, the new-task picker and the settings', async () => {
    await loadDictionary('zh-CN');
    for (const locale of ['en', 'zh-CN'] as const) {
      const say = (key: Parameters<typeof translate>[1]) => translate(locale, key);
      expect(say('composer.repository')).toBe(say('contextInsights.project'));
      expect(say('settings.projectMemory.project')).toBe(say('contextInsights.project'));
      expect(say('temporaryWorkspace.option')).toBe(say('temporaryWorkspace.name'));
      expect(say('contextInsights.project.none')).toBe(say('temporaryWorkspace.name'));
    }
    expect(translate('en', 'temporaryWorkspace.name')).toBe('Scratch');
    expect(translate('en', 'composer.repository')).toBe('Project');
    expect(translate('en', 'sidebar.addWorkspace')).toBe('New project');
    expect(translate('zh-CN', 'temporaryWorkspace.name')).toBe('空白项目');
    expect(translate('zh-CN', 'sidebar.addWorkspace')).toBe('新建项目');
  });
});
