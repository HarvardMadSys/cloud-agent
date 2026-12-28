// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { OverviewSubagent } from './activityOverview';

vi.mock('./SubagentConversation', () => {
  throw new Error('offline');
});

it('leaves a way back to the main agent when the code does not arrive', async () => {
  const { DeferredSubagentConversation } = await import('./DeferredSubagentConversation');
  const onBack = vi.fn();
  render(
    <DeferredSubagentConversation
      agent={{} as OverviewSubagent}
      events={[]}
      jobId="ajob_1"
      onBack={onBack}
    />,
  );
  expect(await screen.findByRole('button', { name: 'Retry' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '← Back to main agent' }));
  expect(onBack).toHaveBeenCalledOnce();
});
