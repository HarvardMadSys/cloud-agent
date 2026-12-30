// @vitest-environment jsdom
import '@/test/jobDetailPage';
import '@/test/panelsLoaded';
import '@/test/composerParts';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getMcpThreadBindings, updateMcpThreadBinding } from '@/lib/api/mcp';
import {
  getSshThreadBindings,
  listSshServers,
  replaceSshThreadBindings,
} from '@/lib/api/sshServers';
import type { AgentJob } from '@/components/features/agents/types';
import { cancelAgentJob } from '@/lib/api/agents';
import { deferred } from '@/test/deferred';
import { makeJob, resetJobDetailMocks } from '@/test/jobDetailTestFixtures';
import { mcpBinding } from '@/test/mcp';
import { sshServer } from '@/test/sshServers';
import { JobDetail } from './JobDetail';

vi.mock('@/lib/api/sshServers', () => ({
  getSshThreadBindings: vi.fn(),
  listSshServers: vi.fn(),
  replaceSshThreadBindings: vi.fn(),
}));

const notes = mcpBinding({ connection_label: 'Notes' });
const gpu = { server_id: 'gpu', name: 'gpu', status: 'ready', enabled: true } as const;

beforeEach(() => {
  resetJobDetailMocks();
  vi.mocked(getMcpThreadBindings)
    .mockReset()
    .mockResolvedValue({ bindings: [notes] });
  vi.mocked(updateMcpThreadBinding).mockReset();
  vi.mocked(listSshServers).mockResolvedValue({
    configured: true,
    servers: [sshServer({ id: 'gpu', name: 'gpu', status: 'ready' })],
  });
  vi.mocked(getSshThreadBindings).mockReset().mockResolvedValue([gpu]);
  vi.mocked(replaceSshThreadBindings).mockReset();
});
afterEach(() => cleanup());

const chips = [
  { kind: 'MCP', name: 'Notes', read: getMcpThreadBindings, send: updateMcpThreadBinding },
  { kind: 'SSH', name: 'gpu', read: getSshThreadBindings, send: replaceSshThreadBindings },
];

describe.each(chips)('the chip of an $kind server in a chat', ({ kind, name, read, send }) => {
  const plus = () => fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  function openMenu() {
    plus();
    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(kind) }));
  }
  /** The + menu has been opened and closed: the SSH servers are read then. */
  async function openChat(job: Partial<AgentJob> = {}) {
    render(<JobDetail job={makeJob({ threadId: 'thread-existing', ...job })} />);
    openMenu();
    await screen.findByRole('switch', { name });
    plus();
    return screen.getByRole('button', { name: `Remove ${name}` });
  }

  it('says why it stays when the servers cannot be read, and sends nothing', async () => {
    const remove = await openChat();
    vi.mocked(read).mockRejectedValue(new Error('The service is away.'));
    openMenu();
    expect(await screen.findByRole('alert')).toHaveTextContent('The service is away.');
    plus();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await act(async () => fireEvent.click(remove));
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('The service is away.');
    expect(remove).toBeInTheDocument();
    expect(remove).not.toHaveAttribute('aria-disabled');
  });

  it('says why it stays when the change is refused, until it goes', async () => {
    const remove = await openChat();
    vi.mocked(send).mockRejectedValueOnce(new Error('Not saved.'));
    await act(async () => fireEvent.click(remove));
    expect(screen.getByRole('alert')).toHaveTextContent('Not saved.');

    vi.mocked(updateMcpThreadBinding).mockResolvedValue({
      bindings: [{ ...notes, enabled: false }],
    });
    vi.mocked(replaceSshThreadBindings).mockResolvedValue([]);
    await act(async () => fireEvent.click(remove));
    expect(remove).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('is still turned off when the reader leaves before the servers are read again', async () => {
    const remove = await openChat();
    const now = deferred<never>();
    vi.mocked(read).mockReturnValueOnce(now.promise);
    fireEvent.click(remove);
    cleanup();
    expect(send).not.toHaveBeenCalled();
    await act(async () => now.resolve((kind === 'MCP' ? { bindings: [notes] } : [gpu]) as never));
    expect(send).toHaveBeenCalledOnce();
  });

  it('takes its message away as the menu opens', async () => {
    const remove = await openChat();
    vi.mocked(send).mockRejectedValueOnce(new Error('Not saved.'));
    await act(async () => fireEvent.click(remove));
    expect(screen.getByRole('alert')).toHaveTextContent('Not saved.');
    plus();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('leaves the message of a failed Stop', async () => {
    vi.mocked(cancelAgentJob).mockRejectedValueOnce(new Error('It could not be stopped.'));
    const remove = await openChat({ state: 'running' });
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Stop' })));
    const stop = screen.getByRole('alert').textContent;
    vi.mocked(updateMcpThreadBinding).mockResolvedValue({ bindings: [] });
    vi.mocked(replaceSshThreadBindings).mockResolvedValue([]);
    await act(async () => fireEvent.click(remove));
    expect(remove).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(stop!);
  });

  it('leaves it to the menu to say why its switch did not change', async () => {
    render(<JobDetail job={makeJob({ threadId: 'thread-existing' })} />);
    openMenu();
    vi.mocked(send).mockRejectedValueOnce(new Error('Not saved.'));
    const toggle = await screen.findByRole('switch', { name });
    await act(async () => fireEvent.click(toggle));
    // Once, in the menu.
    expect(screen.getByRole('dialog')).toContainElement(screen.getByRole('alert'));
  });
});
