// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ComputeAllocation } from '@/lib/api/compute';
import { allocationFields, renewalPolicy } from '@/test/compute';

import ServerDetail from './ServerDetail';

afterEach(cleanup);

const WAITS = /cannot be released while the move of its Host to a replacement node is blocked/;
const release = { label: 'Release server', onSelect: vi.fn() };

function renderServer(change: Partial<ComputeAllocation>, offered?: typeof release) {
  const allocation: ComputeAllocation = {
    ...allocationFields,
    id: 'resource-a',
    name: 'CloudLab experiment',
    provider_id: 'cloudlab',
    state: 'ready',
    desired_state: 'present',
    external_id: 'experiment-a',
    expires_at: '2026-10-05T08:00:00Z',
    observed_at: '2026-10-04T08:00:00Z',
    revision: 2,
    allowed_actions: ['remove'],
    blocked_reasons: [],
    nodes: [],
    policy: renewalPolicy(),
    rotation: {
      enabled: true,
      decide_at: null,
      replace_after: null,
      last: {
        id: 'move-a',
        state: 'blocked',
        step: 'preparing_candidate',
        message: 'The replacement node could not be prepared.',
        updated_at: '2026-10-04T08:00:00Z',
        completed_at: null,
      },
    },
    ...change,
  };
  render(
    <ServerDetail
      allocation={allocation}
      allocations={[allocation]}
      catalog={null}
      connections={[]}
      operations={[]}
      activity={[]}
      tab="overview"
      onTab={vi.fn()}
      release={offered}
      placement={null}
      hostControls={null}
      onOperation={vi.fn()}
      onShowOperation={vi.fn()}
      onConnectionSaved={vi.fn()}
      onPolicySaved={vi.fn()}
      onRemoved={vi.fn()}
      onPartialRemoval={vi.fn()}
    />,
  );
}

describe('a server whose release is not offered', () => {
  it('names the blocked move and the steps before a release', () => {
    renderServer({});
    expect(screen.getByText(WAITS)).toHaveTextContent('resolve that before you cancel');
  });

  it.each([
    ['the release is offered', {}, release],
    ['its release has begun', { desired_state: 'absent' as const }, undefined],
    ['the server has ended', { state: 'terminated' }, undefined],
    ['nothing moved', { rotation: undefined }, undefined],
  ])('names no move when %s', (_when, change, offered) => {
    renderServer(change, offered);
    expect(screen.queryByText(WAITS)).not.toBeInTheDocument();
  });
});
