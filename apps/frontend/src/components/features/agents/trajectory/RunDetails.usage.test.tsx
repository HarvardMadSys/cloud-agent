// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps, ReactElement } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentJobUsage, type AgentJobUsageApi } from '@/lib/api/agents';
import { loadDictionary } from '@/lib/i18n/translate';
import { deferred } from '@/test/deferred';
import { LanguageMenu } from '@/test/locale';
import { jobUsage } from '@/test/responses';

import { RunDetails } from './RunDetails';
import { AgentReadProvider } from '../AgentReadProvider';
import { PUSH_BATCH_MS, receiveHint, resetAgentPush } from '../agentPush';
import { RunUsageProvider, useRunUsage } from '../conversation/LedgerUsage';
import type { AgentJob } from '../types';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('@/lib/api/agents', () => ({ getAgentJobUsage: vi.fn() }));

beforeEach(() => {
  vi.mocked(getAgentJobUsage).mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function usage(): AgentJobUsageApi {
  return jobUsage({ input_tokens: 1000, output_tokens: 200 });
}

/** Usage whose runtime-reported input names the snapshot, for assertions. */
function usageWithTokens(tokensIn: number): AgentJobUsageApi {
  const snapshot = usage();
  snapshot.runtime = { ...snapshot.runtime, input_tokens: tokensIn };
  return snapshot;
}

function Panel(props: Partial<ComponentProps<typeof RunDetails>>) {
  return (
    <RunDetails
      jobId="ajob_0"
      turnNo={2}
      tab="usage"
      attempts={[]}
      onSelectTab={vi.fn()}
      onOpenGitDiff={vi.fn()}
      {...props}
    />
  );
}

function show(element: ReactElement) {
  return render(<AgentReadProvider>{element}</AgentReadProvider>);
}

describe('the usage of a run', () => {
  it('says a turn on a provided model ran on the deployment’s key, not the owner’s provider', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue({
      ...usage(),
      source: 'provided',
    });
    show(<Panel />);
    expect(await screen.findByText(/a model this deployment provides/)).toBeInTheDocument();
    expect(screen.getByText('Cost')).toBeInTheDocument();
    expect(screen.queryByText(/\$/)).toBeNull();
  });

  it('shows what the agent reported, with no billing line for a turn on an owner connection, and stops polling', async () => {
    vi.useFakeTimers();
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    show(<Panel />);
    await act(async () => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText('1,000')).toBeInTheDocument();
    expect(screen.getByText('200')).toBeInTheDocument();
    expect(screen.queryByText('Cost')).toBeNull();
    expect(screen.queryByText('Ledger')).toBeNull();
    expect(screen.getAllByText('Not recorded').length).toBeGreaterThan(0);
    expect(screen.queryByText(/\$/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Refresh' })).toBeNull();
    // A pending Gateway ledger would be read again; this one never fills in.
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });

  it('shows usage the change stream sent without reading it again', async () => {
    vi.useFakeTimers();
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    await act(async () => {
      show(<Panel jobId="ajob_pushed" />);
    });
    expect(screen.getByText('1,000')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);

    const pushed = usage();
    pushed.runtime = { ...pushed.runtime, input_tokens: 4321 };
    act(() => receiveHint('usage', 'ajob_pushed', pushed));
    await act(async () => vi.advanceTimersByTimeAsync(PUSH_BATCH_MS));

    expect(screen.getByText('4,321')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
    resetAgentPush();
  });

  it('keeps the newer of the usage it read and the usage it was pushed', async () => {
    vi.useFakeTimers();
    const read = usage();
    read.version = '0005';
    read.runtime = { ...read.runtime, input_tokens: 5555 };
    vi.mocked(getAgentJobUsage).mockResolvedValue(read);
    await act(async () => {
      show(<Panel jobId="ajob_versions" />);
    });
    expect(screen.getByText('5,555')).toBeInTheDocument();

    // Computed before that read, delivered after it.
    const older = usage();
    older.version = '0004';
    older.runtime = { ...older.runtime, input_tokens: 4444 };
    act(() => receiveHint('usage', 'ajob_versions', older));
    await act(async () => vi.advanceTimersByTimeAsync(PUSH_BATCH_MS));
    expect(screen.getByText('5,555')).toBeInTheDocument();
    expect(screen.queryByText('4,444')).toBeNull();
    resetAgentPush();
  });

  it('reuses a settled snapshot when the same account reopens the panel', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    const panel = <Panel jobId="ledger-same-owner" />;
    const view = render(<AgentReadProvider>{panel}</AgentReadProvider>);
    await waitFor(() => expect(screen.getByText('1,000')).toBeInTheDocument());
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);

    // The shell keeps the provider mounted across one panel closing.
    view.rerender(<AgentReadProvider>{null}</AgentReadProvider>);
    view.rerender(<AgentReadProvider>{panel}</AgentReadProvider>);
    await waitFor(() => expect(screen.getByText('1,000')).toBeInTheDocument());
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });

  it('shows the next account its own usage, never the previous account snapshot', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(1111));
    const first = render(
      <AgentReadProvider userId="alice">
        <Panel jobId="ajob_shared" />
      </AgentReadProvider>,
    );
    await waitFor(() => expect(screen.getByText('1,111')).toBeInTheDocument());
    first.unmount();

    vi.mocked(getAgentJobUsage).mockClear();
    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(2222));
    render(
      <AgentReadProvider userId="bob">
        <Panel jobId="ajob_shared" />
      </AgentReadProvider>,
    );

    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(screen.queryByText('1,111')).toBeNull();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });

  it('ignores a usage read that outlives its account', async () => {
    const held = deferred<AgentJobUsageApi>();
    vi.mocked(getAgentJobUsage).mockImplementation(() => held.promise);
    const first = render(
      <AgentReadProvider userId="alice">
        <Panel jobId="ajob_late" />
      </AgentReadProvider>,
    );
    first.unmount();

    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(2222));
    render(
      <AgentReadProvider userId="bob">
        <Panel jobId="ajob_late" />
      </AgentReadProvider>,
    );
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());

    // Alice's read lands after the switch; it belongs to a scope that is gone.
    held.resolve(usageWithTokens(1111));
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(screen.queryByText('1,111')).toBeNull();
  });

  it('drops a read that left under one account when the same panel joins another', async () => {
    let aliceRead!: (value: AgentJobUsageApi) => void;
    vi.mocked(getAgentJobUsage).mockImplementationOnce(
      () =>
        new Promise<AgentJobUsageApi>((resolve) => {
          aliceRead = resolve;
        }),
    );
    const view = render(
      <AgentReadProvider userId="alice">
        <Panel jobId="ajob_rejoin" />
      </AgentReadProvider>,
    );

    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(2222));
    view.rerender(
      <AgentReadProvider userId="bob">
        <Panel jobId="ajob_rejoin" />
      </AgentReadProvider>,
    );
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(getAgentJobUsage).toHaveBeenCalledTimes(2);

    aliceRead(usageWithTokens(1111));
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(screen.queryByText('1,111')).toBeNull();
  });
});

describe('RunDetails beside the conversation', () => {
  /** The conversation's own line for the turn, from the read the job view owns. */
  function ConversationTokens() {
    const input = useRunUsage()?.data?.runtime?.input_tokens;
    return <output aria-label="Conversation input">{input ?? 'none'}</output>;
  }

  it('shares one usage read with the conversation, and shows what the conversation reads next', async () => {
    vi.useFakeTimers();
    const running = { id: 'ajob_live', state: 'running' } as AgentJob;
    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(1111));
    await act(async () => {
      show(
        <RunUsageProvider job={running}>
          <ConversationTokens />
          <Panel jobId="ajob_live" turnNo={7} />
        </RunUsageProvider>,
      );
    });
    await act(async () => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByLabelText('Conversation input')).toHaveTextContent('1111');
    expect(screen.getByText('1,111')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);

    // The conversation reads a running turn again on its clock; the panel shows that answer.
    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(2222));
    await act(async () => vi.advanceTimersByTimeAsync(15_000));
    expect(screen.getByLabelText('Conversation input')).toHaveTextContent('2222');
    expect(screen.getByText('2,222')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(2);
  });
});

describe('RunDetails across a change of language', () => {
  // Loaded first: these tests read Chinese synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => localStorage.clear());

  function renderUsage() {
    return render(
      <LocaleProvider>
        <AgentReadProvider>
          <LanguageMenu />
          <Panel />
        </AgentReadProvider>
      </LocaleProvider>,
    );
  }

  // A failed read is not kept, so running it again for a change of language read the usage twice.
  it('says a failed usage read again in the new language, without reading again', async () => {
    vi.mocked(getAgentJobUsage).mockRejectedValue('offline');
    renderUsage();
    expect(await screen.findByText('Could not load usage')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(screen.getByText('无法加载用量')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });

  it('lets a usage read on its way land through a change of language', async () => {
    const held = deferred<AgentJobUsageApi>();
    vi.mocked(getAgentJobUsage).mockReturnValue(held.promise);
    renderUsage();
    expect(screen.getByText('Loading usage…')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByText('正在加载用量…')).toBeInTheDocument();
    await act(async () => held.resolve(usage()));

    expect(screen.getByRole('heading', { name: '第 2 次运行用量' })).toBeInTheDocument();
    expect(screen.getByText('1,000')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });
});
