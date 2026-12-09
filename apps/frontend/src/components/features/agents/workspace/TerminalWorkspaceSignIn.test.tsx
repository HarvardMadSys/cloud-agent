// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createAgentTerminal,
  deleteAgentTerminal,
  listAgentTerminals,
  resizeAgentTerminal,
  streamAgentTerminal,
  writeAgentTerminalInput,
} from '@/lib/api/agents';

import { terminal, terminalListing } from '@/test/terminals';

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
  createAgentTerminal: vi.fn(),
  deleteAgentTerminal: vi.fn(),
  listAgentTerminals: vi.fn(),
  resizeAgentTerminal: vi.fn(),
  streamAgentTerminal: vi.fn(),
  writeAgentTerminalInput: vi.fn(),
}));

describe('TerminalWorkspace sign-in', () => {
  beforeEach(() => {
    vi.mocked(listAgentTerminals).mockReset().mockResolvedValue(terminalListing([]));
    vi.mocked(createAgentTerminal).mockReset().mockResolvedValue(terminal('term-1'));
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
    expect(createAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), {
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
    expect(createAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), {
      signIn: false,
    });
  });
});

// The failed turn's own Sign in asks the Terminal tab for the same sign-in, and
// sends its message again once the login succeeds: the tab starts the sign-in
// once, and reports only a login that exits 0.
describe('TerminalWorkspace sign-in the page asks for', () => {
  const CODEX = { account: 'ChatGPT', agent: 'Codex', runtime: 'codex' };

  beforeEach(() => {
    vi.mocked(listAgentTerminals).mockReset().mockResolvedValue(terminalListing([]));
    vi.mocked(createAgentTerminal).mockReset().mockResolvedValue(terminal('term-1'));
    vi.mocked(deleteAgentTerminal).mockReset().mockResolvedValue();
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

  it('starts the sign-in once, and says it has', async () => {
    const handled = vi.fn();
    const view = render(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={1}
        onSignInRequestHandled={handled}
      />,
    );
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    expect(createAgentTerminal).toHaveBeenCalledOnce();
    expect(createAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), { signIn: true });
    expect(handled).toHaveBeenCalledWith(1);

    // The same request again starts nothing more; a new one starts another.
    view.rerender(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={1}
        onSignInRequestHandled={handled}
      />,
    );
    expect(createAgentTerminal).toHaveBeenCalledOnce();
    vi.mocked(createAgentTerminal).mockResolvedValue(terminal('term-2'));
    view.rerender(
      <TerminalWorkspace
        jobId="job-1"
        active
        signIn={CODEX}
        signInRequest={2}
        onSignInRequestHandled={handled}
      />,
    );
    await waitFor(() => expect(createAgentTerminal).toHaveBeenCalledTimes(2));
    expect(handled).toHaveBeenLastCalledWith(2);
  });

  it('waits until a terminal can open', async () => {
    const view = render(
      <TerminalWorkspace jobId="job-1" active ready={false} signIn={CODEX} signInRequest={1} />,
    );
    expect(await screen.findByRole('button', { name: 'Sign in to ChatGPT' })).toBeDisabled();
    expect(createAgentTerminal).not.toHaveBeenCalled();
    view.rerender(
      <TerminalWorkspace jobId="job-1" active ready signIn={CODEX} signInRequest={1} />,
    );
    await waitFor(() =>
      expect(createAgentTerminal).toHaveBeenCalledWith('job-1', expect.anything(), {
        signIn: true,
      }),
    );
  });

  it('starts nothing in a chat that offers no sign-in', async () => {
    render(<TerminalWorkspace jobId="job-1" active signInRequest={1} />);
    expect(await screen.findByRole('button', { name: 'New terminal' })).toBeEnabled();
    expect(createAgentTerminal).not.toHaveBeenCalled();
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
  });

  it('reports neither a login that failed nor a shell that ended', async () => {
    const signedIn = vi.fn();
    vi.mocked(createAgentTerminal).mockImplementation(async (_job, _size, options) =>
      terminal(options?.signIn ? 'sign-in' : 'shell'),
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
