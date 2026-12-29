// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import type { ComputeOperation } from '@/lib/api/compute';

import { operation } from './computeTestFixtures';
import { OperationBody, OperationTime } from './OperationBody';

afterEach(cleanup);

const body = (over: Partial<ComputeOperation>, open = false) => (
  <>
    <p id="title">Create birch</p>
    <OperationBody
      operation={operation(over)}
      titleId="title"
      open={open}
      onOperation={vi.fn()}
      onRefused={vi.fn()}
    />
  </>
);

it('says how long an operation has run, and once it ended what came of it', () => {
  const started = new Date(Date.now() - 6 * 60_000).toISOString();
  const time = (state: ComputeOperation['state']) => (
    <OperationTime operation={operation({ state, created_at: started, updated_at: started })} />
  );
  const { rerender, container } = render(time('waiting'));
  expect(container).toHaveTextContent('Started 6 min ago');
  rerender(time('succeeded'));
  expect(container).toHaveTextContent('Done 6m ago');
});

it('says a reason once when it is also what the operation last said', () => {
  const refusal = 'CloudLab rejected the request';
  render(
    body({
      state: 'blocked',
      message: refusal,
      blocked_reasons: [
        { code: 'request_rejected', message: refusal },
        { code: 'storage_offline', message: 'The server storage is offline.' },
      ],
    }),
  );
  expect(screen.getAllByText(refusal)).toHaveLength(1);
  expect(screen.getByText('The server storage is offline.')).toBeInTheDocument();
});

it('names its step where it has said nothing', () => {
  render(body({ state: 'waiting', step: 'waiting_for_drain', message: '' }));
  expect(screen.getAllByText('Waiting for drain').length).toBeGreaterThan(0);
});

it('has the times, the checks and the request of an operation in its details', () => {
  render(
    body(
      {
        state: 'succeeded',
        message: 'The lease was renewed.',
        request_id: 'request-9',
        result: {
          target_expires_at: '2026-12-30T00:00:00Z',
          actual_expires_at: '2026-12-29T00:00:00Z',
          checks: { docker_ready: true, disk_quota: false, kernel: '6.8' },
        },
      },
      true,
    ),
  );
  const value = (label: string) => screen.getByText(label, { selector: 'dt' }).nextElementSibling;
  expect(value('Message')).toHaveTextContent('The lease was renewed.');
  expect(value('Requested expiry')).toHaveTextContent('2026');
  expect(value('Observed expiry')).toHaveTextContent('2026');
  expect(value('Docker ready')).toHaveTextContent('Passed');
  expect(value('Disk quota')).toHaveTextContent('Not ready');
  expect(value('Kernel')).toHaveTextContent('6.8');
  expect(value('Request')).toHaveTextContent('request-9');
});
