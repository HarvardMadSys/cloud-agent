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
