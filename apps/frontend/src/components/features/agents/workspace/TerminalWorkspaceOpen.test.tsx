// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { StrictMode, type ReactElement } from 'react';
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
  type RenderResult,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentTerminalApi, AgentTerminalListApi } from '@/lib/api/agents';
import * as client from '@/lib/api/client';
import { terminal, terminalListing } from '@/test/terminals';

import { TerminalWorkspace } from './TerminalWorkspace';

// Opening a terminal from its workspace, through the real API client: the
// click opens the terminal and its stream in one request, the new pane reads
// that stream as its first connection, and a reconnect resumes the terminal
// with `GET .../stream?after=`, never with another open. An open that fails is
// followed by a listing, in which the panel shows the terminal the failure
// names when its attach failed after its create; a panel that has left by then
// deletes that terminal instead. Only `fetchWithAuth` and xterm stand in;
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
const GONE = 'The live workspace is temporarily unavailable.';
const UNAVAILABLE = { detail: { error: { type: 'workspace_unavailable', message: GONE } } };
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
 * How opens fail, if they do. An attach that fails after its create names the
 * terminal it `made`, which is listed from then on unless `unlisted`: gone
 * again by the time the panel lists.
 */
let openFailure: {
  status: number;
  body: unknown;
  made?: AgentTerminalApi;
  unlisted?: boolean;
} | null;
/** Until it settles, an open that fails is not answered. */
let openHeld: Promise<void> | null;
/** What the answer to an open starts with. */
let openScript: string;

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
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

function deletes(): string[] {
  return requests.filter((request) => request.startsWith('DELETE'));
}

beforeEach(() => {
  requests = [];
  sent = [];
  written.length = 0;
  focusCalls.count = 0;
  listing = terminalListing([]);
  listingAnswers = [];
  openFailure = null;
  openHeld = null;
  openScript = SESSION + ATTACHED + OUTPUT;
  const encoder = new TextEncoder();
  vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (_base, path, init = {}) => {
    const request = `${init.method ?? 'GET'} ${path}`;
    requests.push(request);
    if (request.startsWith('GET') && path.endsWith('/terminals')) {
      return listingAnswers.shift() ?? json(listing);
    }
    if (/\/(resize|input)$/.test(path) || request.startsWith('DELETE')) {
      return new Response(null, { status: 204 });
    }
    if (path.endsWith('/terminals/open') && openFailure) {
      if (openHeld) await openHeld;
      const { status, body, made, unlisted } = openFailure;
      if (made && !unlisted) listing = terminalListing([...listing.terminals, made]);
      return json(body, status, made ? { 'X-Agent-Terminal-Id': made.id } : {});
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

  it('shows the terminal its attach failed on, focused, attached with GET from its start', async () => {
    openFailure = { status: 503, body: UNAVAILABLE, made: OPENED };

    await openOne();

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

  it('shows the terminal it names before the workspace has been listed', async () => {
    const firstListing = deferred<Response>();
    listingAnswers = [firstListing.promise];
    openFailure = { status: 503, body: UNAVAILABLE, made: OPENED };

    await openOne();
    await settled();

    expect(screen.getByRole('application', { name: 'Terminal 1 terminal' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(focusCalls.count).toBe(1);
    firstListing.resolve(json(terminalListing([OPENED])));
  });

  it('shows the terminal it names once, when the first listing brought it already', async () => {
    const firstListing = deferred<Response>();
    const relisted = deferred<Response>();
    listingAnswers = [firstListing.promise, relisted.promise];
    openFailure = { status: 503, body: UNAVAILABLE, made: OPENED };

    await openOne();
    await waitFor(() => expect(listings()).toHaveLength(2));
    firstListing.resolve(json(terminalListing([OPENED])));
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    relisted.resolve(json(terminalListing([OPENED])));
    await settled();

    expect(screen.getAllByRole('tab')).toHaveLength(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows the terminal it names, and adds another one new to the tabs', async () => {
    const elsewhere = terminal('term_x');
    listingAnswers = [
      Promise.resolve(json(terminalListing([]))),
      Promise.resolve(json(terminalListing([elsewhere, OPENED]))),
    ];
    openFailure = { status: 503, body: UNAVAILABLE, made: OPENED };

    await openOne();
    await settled();

    const tabs = within(screen.getByRole('tablist', { name: 'Terminals in pane 1' }));
    expect(tabs.getAllByRole('tab').map((tab) => tab.getAttribute('aria-selected'))).toEqual([
      'false',
      'true',
    ]);
    expect(tabs.getByRole('tab', { name: 'Terminal 2 · bash' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(focusCalls.count).toBe(1);
    await waitFor(() => expect(streams()).toHaveLength(1));
    expect(streams()).toEqual(['GET /v1/agent/jobs/job-1/terminals/term_1/stream?after=0']);
  });

  it('only adds to the tabs what the listing after a failure that names none shows', async () => {
    const [first, second] = ['term_a', 'term_b'].map((id) => terminal(id));
    listingAnswers = [
      Promise.resolve(json(terminalListing([first]))),
      Promise.resolve(json(terminalListing([first, second]))),
    ];
    openFailure = { status: 409, body: REFUSAL };

    render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    fireEvent.click(screen.getByRole('button', { name: 'New terminal' }));
    await settled();

    // One new terminal, but not the open's: it joins the tabs, and the pane,
    // its focus and the failure stay as they were.
    const tabs = within(screen.getByRole('tablist', { name: 'Terminals in pane 1' }));
    expect(tabs.getAllByRole('tab').map((tab) => tab.getAttribute('aria-selected'))).toEqual([
      'true',
      'false',
    ]);
    expect(screen.getByRole('alert')).toHaveTextContent(LOCKED);
    expect(focusCalls.count).toBe(1);
    expect(streams()).toEqual(['GET /v1/agent/jobs/job-1/terminals/term_a/stream?after=0']);
  });

  it('keeps the failure when the terminal it names is not listed', async () => {
    openFailure = { status: 503, body: UNAVAILABLE, made: OPENED, unlisted: true };

    await openOne();
    await settled();

    expect(screen.getByRole('alert')).toHaveTextContent(GONE);
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
    expect(streams()).toEqual([]);
  });

  it('keeps the failure when the listing after it fails too', async () => {
    listingAnswers = [
      Promise.resolve(json(terminalListing([]))),
      Promise.resolve(json(UNAVAILABLE, 503)),
    ];
    openFailure = { status: 503, body: UNAVAILABLE, made: OPENED };

    await openOne();
    await settled();

    expect(screen.getByRole('alert')).toHaveTextContent(GONE);
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
  });

  it('changes nothing once the workspace changed before the listing after it answered', async () => {
    const relisted = deferred<Response>();
    listingAnswers = [
      Promise.resolve(json(terminalListing([]))),
      relisted.promise,
      Promise.resolve(json(terminalListing([]))),
    ];
    openFailure = { status: 503, body: UNAVAILABLE, made: OPENED };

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

describe('an open the panel left while it was pending', () => {
  const ATTACH_FAILED = { status: 503, body: UNAVAILABLE, made: OPENED };
  const REFUSED = { status: 409, body: REFUSAL };
  const DELETED = ['DELETE /v1/agent/jobs/job-1/terminals/term_1'];
  const moveAway = (view: RenderResult) =>
    view.rerender(<TerminalWorkspace jobId="job-2" active />);
  const close = (view: RenderResult) => view.unmount();

  it.each([
    [
      'an attach failure after its create',
      'moved to another job',
      moveAway,
      ATTACH_FAILED,
      DELETED,
    ],
    ['an attach failure after its create', 'closed', close, ATTACH_FAILED, DELETED],
    ['a refusal', 'moved to another job', moveAway, REFUSED, []],
    ['a refusal', 'closed', close, REFUSED, []],
  ])(
    'deletes only the terminal %s names, once the panel %s while it was pending',
    async (_answer, _left, leave, failure, deleted) => {
      const answered = deferred<void>();
      openHeld = answered.promise;
      openFailure = failure;

      const view = render(<TerminalWorkspace jobId="job-1" active />);
      await screen.findByText('No open terminals');
      fireEvent.click(screen.getByRole('button', { name: 'New terminal' }));
      await waitFor(() => expect(opens()).toHaveLength(1));
      leave(view);
      await act(async () => {
        answered.resolve();
        await new Promise((resolve) => setTimeout(resolve, 50));
      });

      expect(deletes()).toEqual(deleted);
      // The old job is not listed again, and nothing of it is shown.
      expect(listings().filter((request) => request === LIST)).toHaveLength(1);
      expect(screen.queryByRole('application')).not.toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    },
  );
});
