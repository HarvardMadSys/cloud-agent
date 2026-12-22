// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { cancelAgentJob, getAgentJobFiles } from '@/lib/api/agents';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

// Below 1024px the workspace is a sheet over the conversation: one layer, with
// the page dimmed and inert behind it, so the page's views go on naming what
// is underneath. jsdom lays nothing out; the browser spec measures the sheet.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/ajob_sheet',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
    }),
  ),
  getAgentJob: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGit: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGitMetadata: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentAttemptTelemetry: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
  getAgentJobFiles: vi.fn(),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [] }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn().mockImplementation(async (threadId: string) => ({
    thread_id: threadId,
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'ajob_sheet',
    latest_turn_no: 1,
    latest_job_state: 'running',
  })),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

/** A run still working, so an Escape that reaches the page would stop it. */
const RUNNING: AgentJob = {
  id: 'ajob_sheet',
  threadId: 'ajob_sheet',
  turnNo: 1,
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'running',
  conversationState: 'running',
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/ajob_sheet',
  runtime: 'claude-code',
  model: 'qwen-test',
  modelConnectionId: TEST_CONNECTION,
  sandbox: 'container',
  attempts: [{ no: 1, status: 'live' }],
  currentAttemptNo: 1,
  events: [],
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

const NARROW = 'not all and (min-width: 1024px)';

/** A window `narrow` or not, which can be resized while the page is open. */
function windowWidth(narrow: boolean) {
  const listeners = new Set<() => void>();
  const state = { narrow };
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      get matches() {
        return query === NARROW && state.narrow;
      },
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
      dispatchEvent: vi.fn(),
    })),
  );
  return (next: boolean) =>
    act(() => {
      state.narrow = next;
      for (const listener of listeners) listener();
    });
}

const scrim = () => document.querySelector<HTMLElement>('[data-sheet-scrim]');

/**
 * What is inert on the page but the header's hidden controls, which are inert
 * of their own while they are not shown (`HeaderSlot`).
 */
const madeInert = () =>
  [...document.querySelectorAll('[inert]')].filter(
    (element) => !element.parentElement?.matches('.agent-conversation-slot[data-shown="false"]'),
  );

beforeEach(() => {
  vi.mocked(cancelAgentJob)
    .mockReset()
    .mockResolvedValue({ id: 'ajob_sheet', state: 'running', cancel_requested: true });
  vi.mocked(getAgentJobFiles)
    .mockReset()
    .mockResolvedValue({ path: '', kind: 'directory', entries: [] });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

/** The page with its workspace opened from the header's toggle. */
function openSheet() {
  render(<JobDetail job={RUNNING} />);
  const toggle = screen.getByRole('button', { name: 'Open workspace' });
  toggle.focus();
  fireEvent.click(toggle);
  return { toggle, sheet: screen.getByRole('dialog', { name: 'Task workspace' }) };
}

describe('the workspace on a narrow screen', () => {
  it('opens as a sheet over the conversation, which keeps its view underneath', () => {
    windowWidth(true);
    const { toggle, sheet } = openSheet();

    expect(sheet).toHaveAttribute('aria-modal', 'true');
    expect(sheet).toHaveClass('max-lg:fixed', 'max-sm:w-full');
    // Focus moves into the sheet, onto its views.
    expect(within(sheet).getByRole('tab', { name: /^Git/ })).toHaveFocus();
    // The conversation is still laid out under the sheet, and the header's
    // views still name it; neither can be reached until the sheet closes.
    const transcript = screen.getByRole('region', { name: 'Task progress' });
    expect(transcript).not.toHaveClass('hidden');
    expect(transcript.closest('[inert]')).not.toBeNull();
    expect(toggle.closest('[inert]')).not.toBeNull();
    const views = toggle.closest('header')!.querySelector('nav[aria-label="Run views"]')!;
    expect(within(views as HTMLElement).getByText('chat')).toHaveAttribute('aria-current', 'page');
    // The dimmed page is the one thing beside the sheet that still takes a click.
    expect(scrim()).not.toBeNull();
    expect(scrim()!.closest('[inert]')).toBeNull();
    // No second way back besides the sheet's own close button.
    expect(within(sheet).queryByRole('button', { name: 'Back to chat' })).toBeNull();
    expect(within(sheet).getByRole('button', { name: 'Close sidebar' })).toBeInTheDocument();
  });

  it('closes on Escape and gives focus back to its button, stopping nothing', async () => {
    windowWidth(true);
    const { toggle, sheet } = openSheet();

    fireEvent.keyDown(within(sheet).getByRole('tab', { name: /^Git/ }), { key: 'Escape' });

    expect(sheet).toHaveAttribute('hidden');
    expect(madeInert()).toEqual([]);
    expect(scrim()).toBeNull();
    await waitFor(() => expect(toggle).toHaveFocus());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('closes from the dimmed page, and from an Escape pressed outside it', async () => {
    windowWidth(true);
    const { toggle, sheet } = openSheet();

    fireEvent.click(scrim()!);
    expect(sheet).toHaveAttribute('hidden');
    await waitFor(() => expect(toggle).toHaveFocus());

    fireEvent.click(toggle);
    expect(sheet).not.toHaveAttribute('hidden');
    // After a click on text that takes no focus, the key comes from the page.
    (document.activeElement as HTMLElement).blur();
    fireEvent.keyDown(document.body, { key: 'Escape' });

    expect(sheet).toHaveAttribute('hidden');
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();
    // With no sheet left open, Escape is the run's Stop again.
    fireEvent.keyDown(document.body, { key: 'Escape' });
    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledTimes(1));
  });

  it('takes the workspace shortcut from inside the sheet', () => {
    windowWidth(true);
    const { sheet } = openSheet();

    fireEvent.keyDown(within(sheet).getByRole('tab', { name: /^Git/ }), {
      key: 'j',
      code: 'KeyJ',
      ctrlKey: true,
    });

    expect(sheet).toHaveAttribute('hidden');
  });

  it('moves beside the conversation when the window widens, and back over it when it narrows', () => {
    const resize = windowWidth(true);
    const { sheet } = openSheet();

    resize(false);

    expect(screen.getByRole('region', { name: 'Task workspace' })).toBe(sheet);
    expect(sheet).not.toHaveAttribute('aria-modal');
    expect(madeInert()).toEqual([]);
    expect(scrim()).toBeNull();

    resize(true);

    expect(screen.getByRole('dialog', { name: 'Task workspace' })).toBe(sheet);
    expect(screen.getByRole('region', { name: 'Task progress' }).closest('[inert]')).not.toBeNull();
    expect(sheet.contains(document.activeElement)).toBe(true);
  });
});

describe('the workspace on a wide screen', () => {
  it('stays a region beside the conversation, with nothing behind it made inert', () => {
    windowWidth(false);
    render(<JobDetail job={RUNNING} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));

    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    expect(workspace).not.toHaveAttribute('aria-modal');
    expect(workspace).not.toHaveAttribute('tabindex');
    expect(madeInert()).toEqual([]);
    expect(scrim()).toBeNull();
  });
});
