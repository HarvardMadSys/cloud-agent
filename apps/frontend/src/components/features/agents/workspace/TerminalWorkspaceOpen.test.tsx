// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { StrictMode, type ReactElement } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentTerminalApi, AgentTerminalListApi } from '@/lib/api/agents';
import * as client from '@/lib/api/client';
import { terminal, terminalListing } from '@/test/terminals';

import { TerminalWorkspace } from './TerminalWorkspace';

// Opening a terminal from its workspace, through the real API client: the
// click opens the terminal and its stream in one request, the new pane reads
// that stream as its first connection, and a reconnect resumes the terminal
// with `GET .../stream?after=`, never with another open. An open that fails is
// followed by a listing, which finds the terminal an attach that failed after
// its create left behind. Only `fetchWithAuth` and xterm stand in;
// `./TerminalWorkspace.test.tsx` covers the rest.

const written = vi.hoisted(() => [] as string[]);
const focusCalls = vi.hoisted(() => ({ count: 0 }));

vi.mock('@xterm/xterm', () => ({
  Terminal: class MockTerminal {
    options: Record<string, unknown>;
    rows = 24;
    cols = 80;
    write = vi.fn((data: Uint8Array | string, callback?: () => void) => {
      written.push(typeof data === 'string' ? data : new TextDecoder().decode(data));
      callback?.();
    });
    writeln = vi.fn((line: string) => written.push(line));
    reset = vi.fn();
    focus = vi.fn(() => {
      focusCalls.count += 1;
    });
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

const OPENED = terminal('term_1', 'bash');
const SESSION = `event: session\ndata: ${JSON.stringify(OPENED)}\n\n`;
const ATTACHED = 'event: attached\ndata: {"seq":0}\n\n';
// "hi", base64.
const OUTPUT = 'event: output\ndata: {"seq":1,"data":"aGk="}\n\n';
const LOCKED = 'The workspace is temporarily locked while the agent prepares or saves it.';
const REFUSAL = { detail: { error: { type: 'workspace_not_ready', message: LOCKED } } };
const UNAVAILABLE = { detail: 'Sandbox manager unavailable' };
const LIST = 'GET /v1/agent/jobs/job-1/terminals';

/** A stream request, its SSE answer written by the test and ended only by it. */
interface Sent {
  request: string;
  end(): void;
}

/** Every request, in order. */
let requests: string[];
let sent: Sent[];
let listing: AgentTerminalListApi;
/** Answers to the next listings, in order; after them, each answers `listing`. */
let listingAnswers: Array<Promise<Response>>;
/**
 * How opens fail, if they do. `creates` is listed from then on, as the
 * terminal an attach that failed after its create leaves behind.
 */
let openFailure: { status: number; body: unknown; creates?: AgentTerminalApi } | null;
/** What the answer to an open starts with. */
let openScript: string;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

/** The streams requested so far: opens and attaches, in order. */
function streams(): string[] {
  return sent.map(({ request }) => request);
}

function listings(): string[] {
  return requests.filter((request) => request.startsWith('GET') && request.endsWith('/terminals'));
}

function opens(): string[] {
  return requests.filter((request) => request.endsWith('/terminals/open'));
}

beforeEach(() => {
  requests = [];
  sent = [];
  written.length = 0;
  focusCalls.count = 0;
  listing = terminalListing([]);
  listingAnswers = [];
  openFailure = null;
  openScript = SESSION + ATTACHED + OUTPUT;
  const encoder = new TextEncoder();
  vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (_base, path, init = {}) => {
    const request = `${init.method ?? 'GET'} ${path}`;
    requests.push(request);
    if (request.startsWith('GET') && path.endsWith('/terminals')) {
      return listingAnswers.shift() ?? json(listing);
    }
    if (/\/(resize|input)$/.test(path)) return new Response(null, { status: 204 });
    if (path.endsWith('/terminals/open') && openFailure) {
      const { status, body, creates } = openFailure;
      if (creates) listing = terminalListing([...listing.terminals, creates]);
      return json(body, status);
    }
    const signal = init.signal;
    if (!signal) throw new Error('A stream request carries a signal');
    let body!: ReadableStreamDefaultController<Uint8Array>;
    const response = new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          body = controller;
        },
      }),
      { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
    );
    // As in a browser, aborting the request fails its body with the reason.
    signal.addEventListener('abort', () => body.error(signal.reason), { once: true });
    if (path.endsWith('/terminals/open')) body.enqueue(encoder.encode(openScript));
    sent.push({ request, end: () => body.close() });
    return response;
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

async function openOne(view: ReactElement = <TerminalWorkspace jobId="job-1" active />) {
  render(view);
  fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));
}

/** Open one once the workspace's listing has answered. */
async function openListed() {
  render(<TerminalWorkspace jobId="job-1" active />);
  await screen.findByText('No open terminals');
  fireEvent.click(screen.getByRole('button', { name: 'New terminal' }));
}

/** Wait until the open and the listing after it have both been answered. */
async function settled() {
  await waitFor(() => expect(listings()).toHaveLength(2));
  await waitFor(() => expect(screen.getByRole('button', { name: 'New terminal' })).toBeEnabled());
}

describe('opening a terminal', () => {
  it('opens it and its stream in one request, and resumes it with GET after its output', async () => {
    await openOne();

    expect(
      await screen.findByRole('application', { name: 'Terminal 1 terminal' }),
    ).toBeInTheDocument();
    await waitFor(() => expect(written.join('')).toContain('hi'));
    expect(streams()).toEqual(['POST /v1/agent/jobs/job-1/terminals/open']);

    // The opened connection drops: the pane resumes this terminal.
    sent[0].end();
    await waitFor(() => expect(streams()).toHaveLength(2));
    expect(streams()[1]).toBe('GET /v1/agent/jobs/job-1/terminals/term_1/stream?after=1');
    expect(written.join('')).toBe('hi');
  });

  it("reads the opened stream first through React's development remount too", async () => {
    await openOne(
      <StrictMode>
        <TerminalWorkspace jobId="job-1" active />
      </StrictMode>,
    );

    await waitFor(() => expect(written.join('')).toContain('hi'));
    expect(streams()).toEqual(['POST /v1/agent/jobs/job-1/terminals/open']);
  });

  it('attaches to a terminal already in the workspace with GET from its start', async () => {
    listing = terminalListing([terminal('term_9')]);

    render(<TerminalWorkspace jobId="job-1" active />);

    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    await waitFor(() => expect(streams()).toHaveLength(1));
    expect(streams()).toEqual(['GET /v1/agent/jobs/job-1/terminals/term_9/stream?after=0']);
  });
});

describe('an open that failed', () => {
  it('shows a refusal as a refused create was shown, and adds no pane', async () => {
    openFailure = { status: 409, body: REFUSAL };

    await openOne();

    expect(await screen.findByRole('alert')).toHaveTextContent(LOCKED);
    await settled();
    // The listing after it found nothing new: the refusal stands.
    expect(listings()).toEqual([LIST, LIST]);
    expect(screen.getByRole('alert')).toHaveTextContent(LOCKED);
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
    expect(streams()).toEqual([]);
  });

  it('says an open answered without its terminal failed, in its own words', async () => {
    openScript = ATTACHED + OUTPUT;

    await openOne();

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not create terminal');
    await settled();
    expect(screen.getByRole('alert')).toHaveTextContent('Could not create terminal');
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
    expect(streams()).toEqual(['POST /v1/agent/jobs/job-1/terminals/open']);
  });

  it('shows the terminal its create left behind, focused, attached with GET from its start', async () => {
    openFailure = { status: 503, body: UNAVAILABLE, creates: OPENED };

    await openListed();

    expect(
      await screen.findByRole('application', { name: 'Terminal 1 terminal' }),
    ).toBeInTheDocument();
    await settled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Terminal 1 · bash' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(focusCalls.count).toBe(1);
    await waitFor(() => expect(streams()).toHaveLength(1));
    expect(streams()).toEqual(['GET /v1/agent/jobs/job-1/terminals/term_1/stream?after=0']);
    expect(opens()).toEqual(['POST /v1/agent/jobs/job-1/terminals/open']);
  });

  it('keeps the failure and the panes when the listing after it adds more than one', async () => {
    const [first, second, third] = ['term_a', 'term_b', 'term_c'].map((id) => terminal(id));
    listingAnswers = [
      Promise.resolve(json(terminalListing([first]))),
      Promise.resolve(json(terminalListing([first, second, third]))),
    ];
    openFailure = { status: 409, body: REFUSAL };

    render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    fireEvent.click(screen.getByRole('button', { name: 'New terminal' }));
    await settled();

    // Both join the tabs; the pane and its focus stay where they were.
    const tabs = within(screen.getByRole('tablist', { name: 'Terminals in pane 1' }));
    expect(tabs.getAllByRole('tab').map((tab) => tab.getAttribute('aria-selected'))).toEqual([
      'true',
      'false',
      'false',
    ]);
    expect(screen.getByRole('alert')).toHaveTextContent(LOCKED);
    expect(focusCalls.count).toBe(1);
    expect(streams()).toEqual(['GET /v1/agent/jobs/job-1/terminals/term_a/stream?after=0']);
  });

  it('keeps the failure when the listing after it fails too', async () => {
    listingAnswers = [
      Promise.resolve(json(terminalListing([]))),
      Promise.resolve(json(UNAVAILABLE, 503)),
    ];
    openFailure = { status: 409, body: REFUSAL };

    await openListed();
    await settled();

    expect(screen.getByRole('alert')).toHaveTextContent(LOCKED);
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
  });

  it('takes no terminal for its own before the workspace has been listed', async () => {
    // A terminal new to the panel may have been there all along, until the
    // workspace's own listing says what was.
    const firstListing = deferred<Response>();
    listingAnswers = [
      firstListing.promise,
      Promise.resolve(json(terminalListing([terminal('term_9')]))),
    ];
    openFailure = { status: 409, body: REFUSAL };

    await openOne();
    await settled();

    expect(
      await screen.findByRole('application', { name: 'Terminal 1 terminal' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(LOCKED);
    expect(focusCalls.count).toBe(0);
    firstListing.resolve(json(terminalListing([terminal('term_9')])));
  });

  it('changes nothing once the workspace changed before the listing after it answered', async () => {
    const relisted = deferred<Response>();
    listingAnswers = [
      Promise.resolve(json(terminalListing([]))),
      relisted.promise,
      Promise.resolve(json(terminalListing([]))),
    ];
    openFailure = { status: 503, body: UNAVAILABLE, creates: OPENED };

    const view = render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByText('No open terminals');
    fireEvent.click(screen.getByRole('button', { name: 'New terminal' }));
    await waitFor(() => expect(listings()).toHaveLength(2));
    // Busy until it knows whether the open made its terminal.
    expect(screen.getByRole('button', { name: 'New terminal' })).toBeDisabled();
    view.rerender(<TerminalWorkspace jobId="job-2" active />);
    await waitFor(() => expect(listings()).toHaveLength(3));
    await screen.findByText('No open terminals');

    await act(async () => {
      relisted.resolve(json(terminalListing([OPENED])));
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    expect(screen.queryByRole('application')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'New terminal' })).toBeEnabled();
    expect(streams()).toEqual([]);
  });
});
