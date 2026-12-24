// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import type { ComponentProps } from 'react';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  type AgentTerminalListApi,
  openAgentTerminal,
  deleteAgentTerminal,
  keepAgentSignIn,
  listAgentTerminals,
  resizeAgentTerminal,
  streamAgentTerminal,
  writeAgentTerminalInput,
} from '@/lib/api/agents';

import { terminal, terminalListing, openedTerminal } from '@/test/terminals';

import { TerminalWorkspace } from './TerminalWorkspace';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';

vi.mock('@xterm/xterm', () => import('@/test/xterm'));

vi.mock('@xterm/addon-fit', () => import('@/test/xterm'));

vi.mock('@/lib/api/agents', () => ({
  openAgentTerminal: vi.fn(),
  deleteAgentTerminal: vi.fn(),
  keepAgentSignIn: vi.fn(),
  listAgentTerminals: vi.fn(),
  resizeAgentTerminal: vi.fn(),
  streamAgentTerminal: vi.fn(),
  writeAgentTerminalInput: vi.fn(),
}));

describe('TerminalWorkspace sign-in', () => {
  beforeEach(() => {
    vi.mocked(listAgentTerminals).mockReset().mockResolvedValue(terminalListing([]));
    vi.mocked(openAgentTerminal)
      .mockReset()
      .mockResolvedValue(openedTerminal(terminal('term-1')));
    vi.mocked(deleteAgentTerminal).mockReset();
    vi.mocked(resizeAgentTerminal).mockReset().mockResolvedValue();
    vi.mocked(writeAgentTerminalInput).mockReset().mockResolvedValue();
    vi.mocked(streamAgentTerminal)
      .mockReset()
      .mockImplementation(async (_job, _terminal, opts) => {
        opts.onAttached({ seq: 0 });
      });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('offers a chat on its own subscription the agent’s own sign-in, in a terminal', async () => {
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={{ account: 'Claude', agent: 'Claude Code', runtime: 'claude-code' }}
      />,
    );
    const signIn = await screen.findByRole('button', { name: 'Sign in to Claude' });
    expect(screen.getByText(/paste the code Claude gives you/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Sign in to Claude' }));
    const about = screen.getByRole('dialog', { name: 'About Sign in to Claude' });
    expect(about).toHaveTextContent(/this service never receives it/);
    expect(about).toHaveTextContent(/lasts until the sandbox stops/);
    await waitFor(() => expectReady(signIn));
    fireEvent.click(signIn);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    expect(openAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), {
      signIn: true,
    });
  });

  it('names a ChatGPT plan’s device code step', async () => {
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={{ account: 'ChatGPT', agent: 'Codex', runtime: 'codex' }}
      />,
    );
    expect(await screen.findByRole('button', { name: 'Sign in to ChatGPT' })).toBeInTheDocument();
    expect(screen.getByText(/allow device code sign-in/)).toBeInTheDocument();
  });

  it('names a Grok plan’s device code step', async () => {
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={{ account: 'Grok', agent: 'Grok Build', runtime: 'grok' }}
      />,
    );
    expect(await screen.findByRole('button', { name: 'Sign in to Grok' })).toBeInTheDocument();
    expect(screen.getByText(/sign in to Grok, and enter the code/)).toBeInTheDocument();
  });

  it('tells a chat whose sign-in is kept that the owner’s other chats start signed in', async () => {
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={{ account: 'ChatGPT', agent: 'Codex', runtime: 'codex', kept: true }}
      />,
    );
    expect(await screen.findByRole('button', { name: 'Sign in to ChatGPT' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Sign in to ChatGPT' }));
    const about = screen.getByRole('dialog', { name: 'About Sign in to ChatGPT' });
    expect(about).toHaveTextContent(/forget it under Settings → Models/);
    expect(screen.getByText(/The sign-in is kept, encrypted, for your other tasks/)).toBeVisible();
    expect(about).not.toHaveTextContent(/this service never receives it/);
    expect(about).not.toHaveTextContent(/until the sandbox stops/);
  });

  it('offers no sign-in to a chat on a model connection', async () => {
    render(<TerminalWorkspace jobId="job-1" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    expect(screen.queryByRole('button', { name: /Sign in to/ })).not.toBeInTheDocument();
    expect(openAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), {
      signIn: false,
    });
  });
});

describe('TerminalWorkspace sign-in the page asks for', () => {
  const CODEX = { account: 'ChatGPT', agent: 'Codex', runtime: 'codex' };
  const signedIn = vi.fn();

  const panel = (props: Partial<ComponentProps<typeof TerminalWorkspace>> = {}) => (
    <TerminalWorkspace jobId="job-1" active signIn={CODEX} onSignedIn={signedIn} {...props} />
  );

  function loginsSucceed() {
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: 0 });
    });
  }

  /** What each terminal's stream reports to its pane, for the test to end it later. */
  function heldLogins() {
    const streams = new Map<string, Parameters<typeof streamAgentTerminal>[2]>();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      streams.set(terminalId, opts);
      opts.onAttached({ seq: 0 });
    });
    return streams;
  }

  async function pressSignIn() {
    const signIn = await screen.findByRole('button', { name: 'Sign in to ChatGPT' });
    await waitFor(() => expectReady(signIn));
    fireEvent.click(signIn);
  }

  beforeEach(() => {
    signedIn.mockReset();
    vi.mocked(listAgentTerminals).mockReset().mockResolvedValue(terminalListing([]));
    vi.mocked(openAgentTerminal)
      .mockReset()
      .mockResolvedValue(openedTerminal(terminal('term-1')));
    vi.mocked(deleteAgentTerminal).mockReset().mockResolvedValue();
    vi.mocked(keepAgentSignIn).mockReset().mockResolvedValue(true);
    vi.mocked(resizeAgentTerminal).mockReset().mockResolvedValue();
    vi.mocked(writeAgentTerminalInput).mockReset().mockResolvedValue();
    vi.mocked(streamAgentTerminal)
      .mockReset()
      .mockImplementation(async (_job, _terminal, opts) => {
        opts.onAttached({ seq: 0 });
      });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('waits for the listing, which says whether a slot is free, then starts the sign-in once, and says it has', async () => {
    const answer = held<AgentTerminalListApi>();
    vi.mocked(listAgentTerminals).mockReturnValue(answer.promise);
    const handled = vi.fn();
    const asked = () => (
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={1}
        onSignInRequestHandled={handled}
      />
    );
    const view = render(asked());
    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalled());
    expect(openAgentTerminal).not.toHaveBeenCalled();
    await answer.answer(terminalListing([]));

    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    expect(openAgentTerminal).toHaveBeenCalledOnce();
    expect(openAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), { signIn: true });
    expect(handled).toHaveBeenCalledWith(1);

    view.rerender(asked());
    expect(openAgentTerminal).toHaveBeenCalledOnce();
  });

  it('shows the login still running instead of starting a second one', async () => {
    const streams = heldLogins();
    vi.mocked(openAgentTerminal)
      .mockResolvedValueOnce(openedTerminal(terminal('sign-in-1')))
      .mockResolvedValueOnce(openedTerminal(terminal('shell')))
      .mockResolvedValueOnce(openedTerminal(terminal('sign-in-2')));
    const handled = vi.fn();
    const asked = (request: number) => (
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={request}
        onSignInRequestHandled={handled}
      />
    );
    const view = render(asked(1));
    await waitFor(() => expect(streams.has('sign-in-1')).toBe(true));
    const shell = screen.getByRole('button', { name: 'New terminal' });
    await waitFor(() => expectReady(shell));
    fireEvent.click(shell);
    expect(await screen.findByRole('tab', { name: 'Terminal 2 · zsh' })).toHaveAttribute(
      'aria-selected',
      'true',
    );

    view.rerender(asked(2));
    await waitFor(() => expect(handled).toHaveBeenLastCalledWith(2));
    expect(screen.getByRole('tab', { name: 'Terminal 1 · zsh' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(openAgentTerminal).toHaveBeenCalledTimes(2);

    act(() => streams.get('sign-in-1')?.onExit({ seq: 1, exit_code: 1 }));
    view.rerender(asked(3));
    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledTimes(3));
    expect(openAgentTerminal).toHaveBeenLastCalledWith('job-1', expect.anything(), {
      signIn: true,
    });
    expect(handled).toHaveBeenLastCalledWith(3);
  });

  it('goes to no terminal while another is being opened', async () => {
    heldLogins();
    vi.mocked(openAgentTerminal)
      .mockResolvedValueOnce(openedTerminal(terminal('sign-in-1')))
      .mockResolvedValueOnce(openedTerminal(terminal('shell')))
      .mockReturnValueOnce(held<Awaited<ReturnType<typeof openAgentTerminal>>>().promise);
    render(panel());
    await pressSignIn();
    const addTerminal = async () => {
      await waitFor(() => expectReady(screen.getByRole('button', { name: 'New terminal' })));
      fireEvent.click(screen.getByRole('button', { name: 'New terminal' }));
    };
    await screen.findByRole('tab', { name: 'Terminal 1 · zsh' });
    await addTerminal();
    await screen.findByRole('tab', { name: 'Terminal 2 · zsh' });
    await addTerminal();
    const signIn = screen.getByRole('button', { name: 'Sign in to ChatGPT' });
    press(signIn);
    expectWaiting(signIn);
    expect(screen.getByRole('tab', { name: 'Terminal 2 · zsh' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('keeps the request while every slot is taken, and starts it once one frees', async () => {
    const streams = heldLogins();
    vi.mocked(listAgentTerminals).mockResolvedValue(
      terminalListing([terminal('shell')], { max_sessions: 1 }),
    );
    render(<TerminalWorkspace jobId="job-1" active signIn={CODEX} signInRequest={1} />);
    await waitFor(() => expect(streams.has('shell')).toBe(true));
    expect(openAgentTerminal).not.toHaveBeenCalled();

    act(() => streams.get('shell')?.onExit({ seq: 1, exit_code: 0 }));
    await waitFor(() =>
      expect(openAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), {
        signIn: true,
      }),
    );
  });

  it('never counts a login closed by hand, even one that reports 0 as it closes', async () => {
    const streams = heldLogins();
    const closed = held<void>();
    vi.mocked(deleteAgentTerminal).mockReturnValue(closed.promise);
    render(panel({ signInRequest: 1 }));
    await waitFor(() => expect(streams.has('term-1')).toBe(true));
    fireEvent.click(await screen.findByRole('button', { name: /^Kill / }));
    act(() => streams.get('term-1')?.onExit({ seq: 1, exit_code: 0 }));
    await closed.answer();
    expect(signedIn).not.toHaveBeenCalled();
  });

  it('still counts a login it could not close', async () => {
    const streams = heldLogins();
    vi.mocked(deleteAgentTerminal).mockRejectedValueOnce(new Error('not closed'));
    vi.mocked(listAgentTerminals)
      .mockResolvedValueOnce(terminalListing([]))
      .mockResolvedValue(terminalListing([terminal('term-1')]));
    render(panel({ signInRequest: 1 }));
    await waitFor(() => expect(streams.has('term-1')).toBe(true));
    fireEvent.click(await screen.findByRole('button', { name: /^Kill / }));
    expect(await screen.findByRole('alert')).toHaveTextContent('not closed');

    act(() => streams.get('term-1')?.onExit({ seq: 1, exit_code: 0 }));
    expect(signedIn).toHaveBeenCalledOnce();
  });

  it('leaves a requested sign-in that could not open to the tab’s own button', async () => {
    vi.mocked(openAgentTerminal)
      .mockRejectedValueOnce(new Error('no room'))
      .mockResolvedValueOnce(openedTerminal(terminal('sign-in')));
    loginsSucceed();
    render(panel({ signInRequest: 1 }));
    expect(await screen.findByRole('alert')).toHaveTextContent('no room');
    expect(openAgentTerminal).toHaveBeenCalledOnce();

    await pressSignIn();
    await waitFor(() => expect(signedIn).toHaveBeenCalledOnce());
    expect(openAgentTerminal).toHaveBeenCalledTimes(2);
  });

  it('waits until a terminal can open', async () => {
    const view = render(
      <TerminalWorkspace jobId="job-1" active ready={false} signIn={CODEX} signInRequest={1} />,
    );
    expect(await screen.findByRole('button', { name: 'Sign in to ChatGPT' })).toBeDisabled();
    expect(openAgentTerminal).not.toHaveBeenCalled();
    view.rerender(
      <TerminalWorkspace jobId="job-1" active ready signIn={CODEX} signInRequest={1} />,
    );
    await waitFor(() =>
      expect(openAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), {
        signIn: true,
      }),
    );
  });

  it('starts nothing in a chat that offers no sign-in', async () => {
    render(<TerminalWorkspace jobId="job-1" active signInRequest={1} />);
    expectReady(await screen.findByRole('button', { name: 'New terminal' }));
    expect(openAgentTerminal).not.toHaveBeenCalled();
  });

  it('reports a sign-in whose login succeeded', async () => {
    loginsSucceed();
    render(panel());
    await pressSignIn();
    await waitFor(() => expect(signedIn).toHaveBeenCalledOnce());
    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-1', 'term-1'));
    expect(signedIn).toHaveBeenCalledOnce();
    expect(keepAgentSignIn).not.toHaveBeenCalled();
  });

  it('keeps a kept sign-in for the owner’s other chats before it reports it', async () => {
    const kept = held<boolean>();
    vi.mocked(keepAgentSignIn).mockReturnValue(kept.promise);
    loginsSucceed();
    render(panel({ signIn: { ...CODEX, kept: true } }));
    await pressSignIn();
    await waitFor(() => expect(keepAgentSignIn).toHaveBeenCalledWith('job-1'));
    expect(signedIn).not.toHaveBeenCalled();
    await kept.answer(true);
    expect(signedIn).toHaveBeenCalledOnce();
    expect(keepAgentSignIn).toHaveBeenCalledOnce();
  });

  it('reports a kept sign-in to no other chat once the page moved on', async () => {
    const kept = held<boolean>();
    vi.mocked(keepAgentSignIn).mockReturnValue(kept.promise);
    loginsSucceed();
    const view = render(panel({ signIn: { ...CODEX, kept: true } }));
    await pressSignIn();
    await waitFor(() => expect(keepAgentSignIn).toHaveBeenCalledWith('job-1'));
    view.rerender(panel({ jobId: 'job-2', signIn: { ...CODEX, kept: true } }));
    await kept.answer(true);
    expect(signedIn).not.toHaveBeenCalled();
  });

  it('still reports a kept sign-in that could not be kept at once', async () => {
    vi.mocked(keepAgentSignIn).mockRejectedValue(new Error('unavailable'));
    loginsSucceed();
    render(panel({ signIn: { ...CODEX, kept: true } }));
    await pressSignIn();
    await waitFor(() => expect(signedIn).toHaveBeenCalledOnce());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('reports neither a login that failed nor a shell that ended', async () => {
    vi.mocked(openAgentTerminal).mockImplementation(async (_job, _size, options) =>
      openedTerminal(terminal(options?.signIn ? 'sign-in' : 'shell')),
    );
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: terminalId === 'sign-in' ? 1 : 0 });
    });
    render(panel());

    const shell = await screen.findByRole('button', { name: 'New terminal' });
    await waitFor(() => expectReady(shell));
    fireEvent.click(shell);
    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-1', 'shell'));

    await pressSignIn();
    expect(await screen.findByRole('tab', { name: 'Terminal 1 · exited' })).toBeInTheDocument();
    expect(signedIn).not.toHaveBeenCalled();
  });
});
