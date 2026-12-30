// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { emptyAdminAnswers } from '../adminKept';
import { managed } from '../servers/poolTestFixtures';
import { RemovedServersDrawer } from './RemovedServersDrawer';
import type { RemovedServer } from './removedServers';

vi.mock('@/lib/api/admin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/admin')>()),
  listAdminAuditLog: vi.fn(async () => ({
    entries: [],
    next_before: null,
    write_failures: { count: 0, latest_at: null },
  })),
}));
vi.mock('@/components/providers', () => ({ useAuth: () => ({ state: { user: { id: 'me' } } }) }));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin',
}));

afterEach(() => {
  cleanup();
  emptyAdminAnswers();
});

const ended = (name: string, host: string, state = 'terminated'): RemovedServer => ({
  name,
  source: 'CloudLab',
  allocation: managed({
    id: `allocation-${name}`,
    name,
    state,
    external_id: `experiment-${name}`,
    nodes: [{ ...managed().nodes[0], id: `node-${name}`, name: 'node 0', hosts: [host] }],
  }),
});
const SIX: RemovedServer[] = [
  ended('oak', 'runner-oak'),
  ended('elm', 'runner-elm'),
  ended('ash', 'runner-ash'),
  ended('fir', 'runner-fir', 'absent'),
  ended('yew', 'runner-yew'),
  { name: 'lab-box', source: 'Own server', host: 'lab-box' },
];
const open = (servers: RemovedServer[]) =>
  render(
    <RemovedServersDrawer
      servers={servers}
      onPool={vi.fn()}
      onForgotten={vi.fn()}
      onClose={vi.fn()}
    />,
  );
const named = () => screen.queryAllByRole('link').map((link) => link.textContent);

describe('the removed servers', () => {
  it('are found by a name, a host, the IDs and why they are out of use', () => {
    open(SIX);
    const search = screen.getByRole('searchbox', { name: 'Search removed servers' });
    const found = (value: string) => {
      fireEvent.change(search, { target: { value } });
      return named();
    };
    expect(named()).toHaveLength(6);
    expect(found(' ELM ')).toEqual(['elm']);
    expect(found('runner-ash')).toEqual(['ash']);
    expect(found('experiment-yew')).toEqual(['yew']);
    // As the page's address and the Audit log name it.
    expect(found('allocation-ash')).toEqual(['ash']);
    expect(found('own server')).toEqual(['lab-box']);
    expect(found('disconnected')).toEqual(['fir']);
    expect(found('birch')).toEqual([]);
    expect(screen.getByText('No matching servers.')).toBeInTheDocument();
    expect(found('')).toHaveLength(6);
  });

  it('have no search while they are few', () => {
    open(SIX.slice(0, 5));
    expect(named()).toHaveLength(5);
    expect(screen.queryByRole('searchbox')).toBeNull();
  });
});
