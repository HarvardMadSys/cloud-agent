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
  async function openChat() {
    render(<JobDetail job={makeJob({ threadId: 'thread-existing' })} />);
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
