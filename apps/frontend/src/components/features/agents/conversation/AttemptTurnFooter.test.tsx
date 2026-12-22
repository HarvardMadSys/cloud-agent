// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import type { ReactNode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getAgentAttemptTelemetry, type AgentAttemptTelemetryApi } from '@/lib/api/agents';
import { readAnswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';

import { AttemptTurnFooter as Footer } from './AttemptTurnFooter';
import type { PendingFigures } from './FooterFigures';
import { EventsRead } from './useArrivals';
import { useFooterDisclosure } from './useFooterDisclosure';
import type { AgentJob } from '../types';

vi.mock('@/lib/api/agents', () => ({ getAgentAttemptTelemetry: vi.fn() }));
vi.mock('./TurnFooter', () => ({
  TurnFooter: ({
    job,
    attemptNo,
    pending,
    failure,
  }: {
    job: AgentJob;
    attemptNo: number;
    pending?: PendingFigures;
    failure?: ReactNode;
  }) => (
    <>
      <output data-testid="telemetry" data-details-pending={pending?.details}>
        {JSON.stringify(job.attempts.find((a) => a.no === attemptNo)?.telemetry ?? null)}
      </output>
      {failure}
    </>
  ),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const job = {
  id: 'ajob_1',
  state: 'done',
  attempts: [
    { id: 10, no: 1, status: 'superseded' },
    { id: 11, no: 2, status: 'finished' },
  ],
  durationMs: 999_000,
} as AgentJob;

function telemetry(attemptId: number): AgentAttemptTelemetryApi {
  return {
    attempt_id: attemptId,
    attempt_no: attemptId - 9,
    continuity_mode: null,
    context_status: null,
    duration_ms: attemptId * 100,
    resources: null,
  };
}

function AttemptTurnFooter(props: { job: AgentJob; attemptNo: number }) {
  return <Footer {...props} variant="settled" disclosure={useFooterDisclosure('turn')} />;
}

describe('AttemptTurnFooter', () => {
  it('loads only the selected attempt, without reloading on unchanged job polls, and hides it from the next selection while that loads', async () => {
    vi.mocked(getAgentAttemptTelemetry).mockResolvedValue(telemetry(10));
    const { rerender } = render(<AttemptTurnFooter job={job} attemptNo={1} />);
    await waitFor(() => expect(screen.getByTestId('telemetry')).toHaveTextContent('1000'));
    expect(getAgentAttemptTelemetry).toHaveBeenCalledWith('ajob_1', 10, expect.any(AbortSignal));
    rerender(<AttemptTurnFooter job={{ ...job, attempts: [...job.attempts] }} attemptNo={1} />);
    expect(getAgentAttemptTelemetry).toHaveBeenCalledTimes(1);
    vi.mocked(getAgentAttemptTelemetry).mockImplementation(() => new Promise(() => {}));
    rerender(<AttemptTurnFooter job={job} attemptNo={2} />);
    expect(screen.getByTestId('telemetry')).toHaveTextContent('null');
  });

  it('clears old detail immediately and ignores late results after switching attempts', async () => {
    let finishOld!: (value: AgentAttemptTelemetryApi) => void;
    vi.mocked(getAgentAttemptTelemetry).mockImplementation((_job, id) => {
      if (id === 10)
        return new Promise((resolve) => {
          finishOld = resolve;
        });
      return Promise.resolve(telemetry(11));
    });
    const { rerender } = render(<AttemptTurnFooter job={job} attemptNo={1} />);
    const oldSignal = vi.mocked(getAgentAttemptTelemetry).mock.calls[0][2]!;
    rerender(<AttemptTurnFooter job={job} attemptNo={2} />);
    expect(oldSignal.aborted).toBe(true);
    expect(screen.getByTestId('telemetry')).toHaveTextContent('null');
    await waitFor(() => expect(screen.getByTestId('telemetry')).toHaveTextContent('1100'));
    await act(async () => {
      finishOld(telemetry(10));
    });
    expect(screen.getByTestId('telemetry')).toHaveTextContent('1100');
    expect(screen.getByTestId('telemetry')).not.toHaveTextContent('1000');
  });

  it('leaves errors unmeasured, supports retry, and rejects mismatched identities', async () => {
    vi.mocked(getAgentAttemptTelemetry)
      .mockResolvedValueOnce(telemetry(11))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(telemetry(10));
    render(<AttemptTurnFooter job={job} attemptNo={1} />);
    await screen.findByText('Could not load this run’s details.');
    expect(screen.getByTestId('telemetry')).toHaveTextContent('null');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText('Could not load this run’s details.');
    expect(screen.getByTestId('telemetry')).not.toHaveTextContent('999000');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.getByTestId('telemetry')).toHaveTextContent('1000'));
  });

  it('keeps loading, with no error, while the server does not answer, and reads again once it does', async () => {
    vi.mocked(getAgentAttemptTelemetry)
      .mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502', 502))
      .mockResolvedValueOnce(telemetry(10));
    render(<AttemptTurnFooter job={job} attemptNo={1} />);
    await act(async () => {});
    expect(getAgentAttemptTelemetry).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Loading this run’s details…')).toBeInTheDocument();
    expect(screen.queryByText('Could not load this run’s details.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();

    // Another read is answered: this one reads again at once.
    act(() => readAnswered());
    await waitFor(() => expect(screen.getByTestId('telemetry')).toHaveTextContent('1000'));
    expect(getAgentAttemptTelemetry).toHaveBeenCalledTimes(2);
  });

  it('reads the current attempt before the events say its number, and not again once they do', async () => {
    vi.mocked(getAgentAttemptTelemetry).mockResolvedValue(telemetry(11));
    const { rerender } = render(
      <AttemptTurnFooter job={{ ...job, currentAttemptId: 11, attempts: [] }} attemptNo={0} />,
    );
    expect(getAgentAttemptTelemetry).toHaveBeenCalledWith('ajob_1', 11, expect.any(AbortSignal));
    await waitFor(() =>
      expect(screen.queryByText('Loading this run’s details…')).not.toBeInTheDocument(),
    );
    rerender(<AttemptTurnFooter job={{ ...job, currentAttemptId: 11 }} attemptNo={2} />);
    expect(screen.getByTestId('telemetry')).toHaveTextContent('1100');
    expect(getAgentAttemptTelemetry).toHaveBeenCalledTimes(1);
  });

  it('keeps room for the measurements until the first events are read, not at every reload', async () => {
    vi.mocked(getAgentAttemptTelemetry).mockResolvedValue(telemetry(11));
    const page = (attemptNo: number, read: boolean) => (
      <EventsRead.Provider value={read}>
        <AttemptTurnFooter job={{ ...job, currentAttemptId: 11 }} attemptNo={attemptNo} />
      </EventsRead.Provider>
    );
    const pending = () => screen.getByTestId('telemetry').dataset.detailsPending;
    const { rerender } = render(page(0, false));
    await act(async () => {});
    expect(pending()).toBe('true');
    rerender(page(2, true));
    expect(pending()).toBe('false');
    rerender(page(2, false));
    expect(pending()).toBe('false');
  });

  it('reads nothing for a turn that never ran', () => {
    render(
      <AttemptTurnFooter job={{ ...job, currentAttemptId: null, attempts: [] }} attemptNo={0} />,
    );
    expect(getAgentAttemptTelemetry).not.toHaveBeenCalled();
    expect(screen.queryByText('Loading this run’s details…')).not.toBeInTheDocument();
  });

  it("refreshes on completion and cannot retain another job's detail", async () => {
    vi.mocked(getAgentAttemptTelemetry).mockResolvedValue(telemetry(10));
    const { rerender } = render(
      <AttemptTurnFooter job={{ ...job, state: 'running' }} attemptNo={1} />,
    );
    await waitFor(() => expect(screen.getByTestId('telemetry')).toHaveTextContent('1000'));
    rerender(<AttemptTurnFooter job={job} attemptNo={1} />);
    await waitFor(() => expect(getAgentAttemptTelemetry).toHaveBeenCalledTimes(2));
    vi.mocked(getAgentAttemptTelemetry).mockImplementation(() => new Promise(() => {}));
    rerender(<AttemptTurnFooter job={{ ...job, id: 'ajob_2' }} attemptNo={1} />);
    expect(screen.getByTestId('telemetry')).toHaveTextContent('null');
  });
});
