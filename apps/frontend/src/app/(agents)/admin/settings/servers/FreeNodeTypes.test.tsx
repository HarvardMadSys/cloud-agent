// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useCallback, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { CloudLabPreferredNodesSnapshot } from '@/lib/api/compute';

import { openAbout } from '../../aboutTestFixtures';
import { FreeNodeTypes } from './FreeNodeTypes';

vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getCloudLabPreferredNodes: vi.fn(),
}));
const read = vi.mocked(api.getCloudLabPreferredNodes);

type NodeType = CloudLabPreferredNodesSnapshot['nodes'][number];
const node = (node_type: string, over: Partial<NodeType> = {}): NodeType => ({
  node_type,
  site: 'Utah',
  available: 12,
  total: 144,
  introduced_year: 2020,
  physical_cores: 16,
  logical_threads: 32,
  memory_gib: 128,
  ...over,
});
const answer = (nodes: NodeType[]): CloudLabPreferredNodesSnapshot => ({
  nodes,
  observed_at: new Date().toISOString(),
  source: 'cloudlab',
  filters: {
    total_greater_than: 20,
    minimum_introduced_year: 2017,
    minimum_physical_cores: 16,
    minimum_memory_gib: 128,
    general_purpose_only: true,
  },
});

function Page({
  first = ['c6525-25g'],
  broken,
  onClose = () => {},
}: {
  first?: string[];
  /** One type alone can be asked for, unless this is left out. */
  broken?: boolean;
  onClose?: () => void;
}) {
  const [chosen, setChosen] = useState(first);
  const [type, setType] = useState<string | null>(null);
  const change = useCallback((next: string[]) => setChosen(next), []);
  const only = broken === undefined ? undefined : { type, broken, onOnly: setType };
  return <FreeNodeTypes chosen={chosen} only={only} onChange={change} onClose={onClose} />;
}
const row = (type: string) => screen.getByRole('row', { name: new RegExp(type) });

beforeEach(() => {
  read.mockResolvedValue(
    answer([node('c6525-25g'), node('d430', { available: 0, total: 40, memory_gib: 1024 })]),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
});

describe('FreeNodeTypes', () => {
  it('shows how many of each type are free and what they have', async () => {
    render(<Page />);
    await screen.findByText('12 of 144');
    expect(
      within(row('d430'))
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    ).toEqual(['0 of 40', 'Utah', '16', '32', '1 TiB', '2020', 'Add']);
    const about = openAbout('Free node types');
    expect(about).toHaveTextContent(
      'General-purpose types from 2017 on, with more than 20 nodes in all and at least 16 cores and 128 GiB of memory.',
    );
    expect(within(about).getByRole('link')).toHaveAttribute(
      'href',
      'https://www.cloudlab.us/portal-hardware.php',
    );
  });

  it('puts a type at the end of the list, or takes it out', async () => {
    render(<Page />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add d430' }));
    expect(screen.getByText('In order: c6525-25g, d430')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove c6525-25g' }));
    expect(screen.getByText('In order: d430')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove d430' }));
    expect(screen.getByText('No node type in the list')).toBeInTheDocument();
  });

  it('asks for one type alone, and goes back to the list', async () => {
    render(<Page broken={false} />);
    const only = await screen.findByRole('button', { name: 'Use only d430' });
    expect(only).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(only);
    expect(only).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText('Only d430, and not the list')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Use only c6525-25g' }));
    expect(only).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Use only c6525-25g' }));
    expect(screen.getByText('In order: c6525-25g')).toBeInTheDocument();
  });

  it('says why no type can be asked for alone', async () => {
    render(<Page broken />);
    expect(await screen.findByRole('button', { name: 'Use only d430' })).toBeDisabled();
    expect(screen.getByText(/Parameters is no JSON object/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add d430' })).toBeEnabled();
  });

  it('offers no type alone where the list is all there is', async () => {
    render(<Page />);
    await screen.findByRole('button', { name: 'Add d430' });
    expect(screen.queryByRole('button', { name: /^Use only/ })).toBeNull();
  });

  it('reads the counts again each minute, and keeps the last ones when that fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<Page />);
    await screen.findByText('12 of 144');
    read.mockResolvedValue(answer([node('c6525-25g', { available: 3 })]));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    await screen.findByText('3 of 144');
    read.mockRejectedValue(new Error('CloudLab did not answer'));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    await waitFor(() =>
      expect(document.body).toHaveTextContent(
        'Could not read which nodes are free: CloudLab did not answer. The counts below are from the previous read.',
      ),
    );
    expect(screen.getByText('3 of 144')).toBeInTheDocument();
  });

  it('says why there are no counts, and reads them again', async () => {
    read.mockRejectedValue(new Error('CloudLab did not answer'));
    render(<Page />);
    await screen.findByText('Could not load node types.');
    expect(screen.getByText('CloudLab did not answer')).toBeInTheDocument();
    read.mockResolvedValue(answer([]));
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText('No node type fits these limits.');
  });

  it('closes with Done', async () => {
    const onClose = vi.fn();
    render(<Page onClose={onClose} />);
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(onClose).toHaveBeenCalledOnce();
  });
});
