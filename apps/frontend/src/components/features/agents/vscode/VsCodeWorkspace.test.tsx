// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { VsCodeWorkspace } from './VsCodeWorkspace';

const read = vi.hoisted(() => ({ current: {} as object }));

vi.mock('../useAgentConfig', () => ({ useAgentConfig: () => read.current }));
vi.mock('./VsCodeEditor', () => ({
  VsCodeEditor: ({ jobId }: { jobId: string }) => <p>VS Code of {jobId}</p>,
}));

afterEach(cleanup);

it('starts VS Code only where the deployment offers it', async () => {
  read.current = { data: { vscode_enabled: false } };
  const { rerender } = render(<VsCodeWorkspace jobId="ajob_1" />);
  expect(screen.getByRole('heading', { name: 'VS Code is turned off' })).toBeVisible();

  read.current = { data: { vscode_enabled: true } };
  rerender(<VsCodeWorkspace jobId="ajob_1" />);
  expect(await screen.findByText('VS Code of ajob_1')).toBeVisible();
  expect(screen.queryByRole('heading')).toBeNull();
});

it('offers to read again whether it is offered', () => {
  read.current = { error: new Error('No answer'), refetch: vi.fn() };
  render(<VsCodeWorkspace jobId="ajob_1" />);
  expect(screen.getByText('No answer')).toBeVisible();
  expect(screen.getByRole('button')).toBeVisible();
});
