// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import { event } from '@/test/storedEvents';
import { RunRawTab } from './RunRawTab';

vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

const records = (count: number) =>
  Array.from({ length: count }, (_, index) =>
    event({ id: index + 1, payload: { text: `record ${index + 1}` } }),
  );

function Raw({ events }: { events: AgentThreadEventApi[] }) {
  return (
    <RunRawTab
      turnNo={1}
      runEvents={events}
      attempts={[[1, events]]}
      attemptNumbers={new Map([[1, 1]])}
    />
  );
}

describe('RunRawTab', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('writes out only the record that arrived, not the turn again', () => {
    const events = records(41);
    const page = render(<Raw events={events.slice(0, 40)} />);
    const written = vi.spyOn(JSON, 'stringify');
    page.rerender(<Raw events={events} />);
    expect(screen.getByText('#41 · message · seq 41')).toBeInTheDocument();
    expect(
      written.mock.calls.filter(([value]) => (value as { payload?: unknown })?.payload),
    ).toHaveLength(1);
  });

  it('downloads every record the turn has by then', async () => {
    const events = records(2);
    const page = render(<Raw events={events.slice(0, 1)} />);
    page.rerender(<Raw events={events} />);
    fireEvent.click(screen.getByRole('button', { name: 'Download' }));

    const [file, name] = vi.mocked(saveFile).mock.lastCall!;
    expect(name).toBe('run-turn-1-events.ndjson');
    const lines = (await file.text()).split('\n');
    expect(lines.map((line) => JSON.parse(line))).toEqual(events);
  });
});
