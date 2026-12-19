// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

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

// A chat that runs its agent on the owner's own subscription signs in with the
// agent's own login, in a terminal of its own. The terminal itself is covered
// in `./TerminalWorkspace.test.tsx`; this stands xterm in with what a pane needs.

vi.mock('@xterm/xterm', () => ({
  Terminal: class MockTerminal {
    options: Record<string, unknown>;
    rows = 24;
    cols = 80;
    write = vi.fn((_data: unknown, callback?: () => void) => callback?.());
    writeln = vi.fn();
    reset = vi.fn();
    focus = vi.fn();
    dispose = vi.fn();

    constructor(options: Record<string, unknown>) {
      this.options = options;
    }

    loadAddon() {}
    open() {}
    onData() {
      return { dispose: vi.fn() };
    }
    onBinary() {
      return { dispose: vi.fn() };
    }
  },
}));

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class MockFitAddon {
    fit = vi.fn();
  },
}));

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
    expect(screen.getByText(/this service never receives it/)).toBeInTheDocument();
    expect(screen.getByText(/after the sandbox stops, sign in here again/)).toBeInTheDocument();
    expect(screen.getByText(/paste the code Claude shows/)).toBeInTheDocument();
    await waitFor(() => expect(signIn).toBeEnabled());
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
    expect(screen.getByText(/sign in to Grok, and enter the code it shows/)).toBeInTheDocument();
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
    expect(
      screen.getByText(/keeps the sign-in, encrypted, for your other chats/),
    ).toBeInTheDocument();
    expect(screen.getByText(/forget it under Settings → Models/)).toBeInTheDocument();
    expect(screen.queryByText(/this service never receives it/)).not.toBeInTheDocument();
    expect(screen.queryByText(/after the sandbox stops/)).not.toBeInTheDocument();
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

// The failed turn's own Sign in asks the Terminal tab for the same sign-in, and
// sends its message again once the login succeeds: the tab starts the sign-in
// once, and reports only a login that exits 0.
/** What a terminal's stream reports to its pane; a test keeps it to end the terminal later. */
type StreamOptions = Parameters<typeof streamAgentTerminal>[2];

describe('TerminalWorkspace sign-in the page asks for', () => {
  const CODEX = { account: 'ChatGPT', agent: 'Codex', runtime: 'codex' };

  beforeEach(() => {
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
    let answer: (listing: AgentTerminalListApi) => void = () => {};
    vi.mocked(listAgentTerminals).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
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
    await act(async () => answer(terminalListing([])));

    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    expect(openAgentTerminal).toHaveBeenCalledOnce();
    expect(openAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), { signIn: true });
    expect(handled).toHaveBeenCalledWith(1);

    // The same request again starts nothing more.
    view.rerender(asked());
    expect(openAgentTerminal).toHaveBeenCalledOnce();
  });

  it('shows the login still running instead of starting a second one', async () => {
    const streams = new Map<string, StreamOptions>();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      streams.set(terminalId, opts);
      opts.onAttached({ seq: 0 });
    });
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
    // A shell opened since takes the pane.
    const shell = screen.getByRole('button', { name: 'New terminal' });
    await waitFor(() => expect(shell).toBeEnabled());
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

    // Once that login has ended, without signing in, a new request starts another.
    act(() => streams.get('sign-in-1')?.onExit({ seq: 1, exit_code: 1 }));
    view.rerender(asked(3));
    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledTimes(3));
    expect(openAgentTerminal).toHaveBeenLastCalledWith('job-1', expect.anything(), {
      signIn: true,
    });
    expect(handled).toHaveBeenLastCalledWith(3);
  });

  it('keeps the request while every slot is taken, and starts it once one frees', async () => {
    const streams = new Map<string, StreamOptions>();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      streams.set(terminalId, opts);
      opts.onAttached({ seq: 0 });
    });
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
    const signedIn = vi.fn();
    const streams = new Map<string, StreamOptions>();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      streams.set(terminalId, opts);
      opts.onAttached({ seq: 0 });
    });
    let closed: () => void = () => {};
    vi.mocked(deleteAgentTerminal).mockReturnValue(
      new Promise<void>((resolve) => {
        closed = resolve;
      }),
    );
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={1}
        onSignedIn={signedIn}
      />,
    );
    await waitFor(() => expect(streams.has('term-1')).toBe(true));
    fireEvent.click(await screen.findByRole('button', { name: /^Kill / }));
    act(() => streams.get('term-1')?.onExit({ seq: 1, exit_code: 0 }));
    await act(async () => closed());
    expect(signedIn).not.toHaveBeenCalled();
  });

  it('still counts a login it could not close', async () => {
    const signedIn = vi.fn();
    const streams = new Map<string, StreamOptions>();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      streams.set(terminalId, opts);
      opts.onAttached({ seq: 0 });
    });
    vi.mocked(deleteAgentTerminal).mockRejectedValueOnce(new Error('not closed'));
    vi.mocked(listAgentTerminals)
      .mockResolvedValueOnce(terminalListing([]))
      .mockResolvedValue(terminalListing([terminal('term-1')]));
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={1}
        onSignedIn={signedIn}
      />,
    );
    await waitFor(() => expect(streams.has('term-1')).toBe(true));
    fireEvent.click(await screen.findByRole('button', { name: /^Kill / }));
    expect(await screen.findByRole('alert')).toHaveTextContent('not closed');

    act(() => streams.get('term-1')?.onExit({ seq: 1, exit_code: 0 }));
    expect(signedIn).toHaveBeenCalledOnce();
  });

  it('leaves a requested sign-in that could not open to the tab’s own button', async () => {
    const signedIn = vi.fn();
    vi.mocked(openAgentTerminal)
      .mockRejectedValueOnce(new Error('no room'))
      .mockResolvedValueOnce(openedTerminal(terminal('sign-in')));
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: 0 });
    });
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={1}
        onSignedIn={signedIn}
      />,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('no room');
    expect(openAgentTerminal).toHaveBeenCalledOnce();

    const signIn = screen.getByRole('button', { name: 'Sign in to ChatGPT' });
    await waitFor(() => expect(signIn).toBeEnabled());
    fireEvent.click(signIn);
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
    expect(await screen.findByRole('button', { name: 'New terminal' })).toBeEnabled();
    expect(openAgentTerminal).not.toHaveBeenCalled();
  });

  it('reports a sign-in whose login succeeded', async () => {
    const signedIn = vi.fn();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: 0 });
    });
    render(<TerminalWorkspace jobId="job-1" active signIn={CODEX} onSignedIn={signedIn} />);
    const signIn = await screen.findByRole('button', { name: 'Sign in to ChatGPT' });
    await waitFor(() => expect(signIn).toBeEnabled());
    fireEvent.click(signIn);
    await waitFor(() => expect(signedIn).toHaveBeenCalledOnce());
    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-1', 'term-1'));
    expect(signedIn).toHaveBeenCalledOnce();
    // Not kept for the owner's other chats: nothing to keep.
    expect(keepAgentSignIn).not.toHaveBeenCalled();
  });

  it('keeps a kept sign-in for the owner’s other chats before it reports it', async () => {
    const signedIn = vi.fn();
    let kept: (value: boolean) => void = () => {};
    vi.mocked(keepAgentSignIn).mockReturnValue(
      new Promise((resolve) => {
        kept = resolve;
      }),
    );
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: 0 });
    });
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={{ ...CODEX, kept: true }}
        onSignedIn={signedIn}
      />,
    );
    const signIn = await screen.findByRole('button', { name: 'Sign in to ChatGPT' });
    await waitFor(() => expect(signIn).toBeEnabled());
    fireEvent.click(signIn);
    await waitFor(() => expect(keepAgentSignIn).toHaveBeenCalledWith('job-1'));
    // The failed message goes again only once the sign-in is kept.
    expect(signedIn).not.toHaveBeenCalled();
    await act(async () => kept(true));
    expect(signedIn).toHaveBeenCalledOnce();
    expect(keepAgentSignIn).toHaveBeenCalledOnce();
  });

  it('reports a kept sign-in to no other chat once the page moved on', async () => {
    const signedIn = vi.fn();
    let kept: (value: boolean) => void = () => {};
    vi.mocked(keepAgentSignIn).mockReturnValue(
      new Promise((resolve) => {
        kept = resolve;
      }),
    );
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: 0 });
    });
    const view = render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={{ ...CODEX, kept: true }}
        onSignedIn={signedIn}
      />,
    );
    const signIn = await screen.findByRole('button', { name: 'Sign in to ChatGPT' });
    await waitFor(() => expect(signIn).toBeEnabled());
    fireEvent.click(signIn);
    await waitFor(() => expect(keepAgentSignIn).toHaveBeenCalledWith('job-1'));
    view.rerender(
      <TerminalWorkspace
        jobId="job-2"
        active
        signIn={{ ...CODEX, kept: true }}
        onSignedIn={signedIn}
      />,
    );
    await act(async () => kept(true));
    expect(signedIn).not.toHaveBeenCalled();
  });

  it('still reports a kept sign-in that could not be kept at once', async () => {
    const signedIn = vi.fn();
    vi.mocked(keepAgentSignIn).mockRejectedValue(new Error('unavailable'));
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: 0 });
    });
    render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={{ ...CODEX, kept: true }}
        onSignedIn={signedIn}
      />,
    );
    const signIn = await screen.findByRole('button', { name: 'Sign in to ChatGPT' });
    await waitFor(() => expect(signIn).toBeEnabled());
    fireEvent.click(signIn);
    await waitFor(() => expect(signedIn).toHaveBeenCalledOnce());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('reports neither a login that failed nor a shell that ended', async () => {
    const signedIn = vi.fn();
    vi.mocked(openAgentTerminal).mockImplementation(async (_job, _size, options) =>
      openedTerminal(terminal(options?.signIn ? 'sign-in' : 'shell')),
    );
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: terminalId === 'sign-in' ? 1 : 0 });
    });
    render(<TerminalWorkspace jobId="job-1" active signIn={CODEX} onSignedIn={signedIn} />);

    const shell = await screen.findByRole('button', { name: 'New terminal' });
    await waitFor(() => expect(shell).toBeEnabled());
    fireEvent.click(shell);
    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-1', 'shell'));

    const signIn = screen.getByRole('button', { name: 'Sign in to ChatGPT' });
    await waitFor(() => expect(signIn).toBeEnabled());
    fireEvent.click(signIn);
    expect(await screen.findByRole('tab', { name: 'Terminal 1 · exited' })).toBeInTheDocument();
    expect(signedIn).not.toHaveBeenCalled();
  });
});
