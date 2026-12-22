// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { useAgentConfig } from './useAgentConfig';

vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));
let account = 'owner-1';
vi.mock('@/components/providers/AuthProvider', () => ({
  useSignedInAccount: () => account,
}));

function config(limit: number): AgentConfigApi {
  return { skill_limits: { max_files: limit } } as unknown as AgentConfigApi;
}

function Limit({ name }: { name: string }) {
  const { data } = useAgentConfig();
  const limits = data?.skill_limits as { max_files?: number } | undefined;
  return <p>{`${name}: ${limits?.max_files ?? 'waiting'}`}</p>;
}

beforeEach(() => {
  account = 'owner-1';
  vi.mocked(getAgentConfig).mockReset();
});

afterEach(cleanup);

it('two views that mount together send one /config read', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue(config(7));

  render(
    <>
      <Limit name="editor" />
      <Limit name="import" />
    </>,
  );

  expect(await screen.findByText('editor: 7')).toBeInTheDocument();
  expect(screen.getByText('import: 7')).toBeInTheDocument();
  expect(getAgentConfig).toHaveBeenCalledTimes(1);
});

it('a view mounted later shows the answer it has while it reads again', async () => {
  vi.mocked(getAgentConfig).mockResolvedValueOnce(config(7));
  const first = render(<Limit name="editor" />);
  expect(await screen.findByText('editor: 7')).toBeInTheDocument();
  first.unmount();

  let answer: (value: AgentConfigApi) => void = () => {};
  vi.mocked(getAgentConfig).mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  render(<Limit name="editor" />);

  expect(screen.getByText('editor: 7')).toBeInTheDocument();
  answer(config(9));
  expect(await screen.findByText('editor: 9')).toBeInTheDocument();
});

it('a session change drops the answer, and another account never sees it', async () => {
  vi.mocked(getAgentConfig).mockResolvedValueOnce(config(7));
  const first = render(<Limit name="editor" />);
  expect(await screen.findByText('editor: 7')).toBeInTheDocument();
  first.unmount();

  clearAccountResources();
  account = 'owner-2';
  let answer: (value: AgentConfigApi) => void = () => {};
  vi.mocked(getAgentConfig).mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  render(<Limit name="editor" />);

  expect(screen.getByText('editor: waiting')).toBeInTheDocument();
  answer(config(3));
  await waitFor(() => expect(screen.getByText('editor: 3')).toBeInTheDocument());
});
