// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { StrictMode, type ReactElement } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentTerminalListApi } from '@/lib/api/agents';
import * as client from '@/lib/api/client';
import { terminal, terminalListing } from '@/test/terminals';

import { TerminalWorkspace } from './TerminalWorkspace';

// Opening a terminal from its workspace, through the real API client: the
// click opens the terminal and its stream in one request, the new pane reads
// that stream as its first connection, and a reconnect resumes the terminal
// with `GET .../stream?after=`, never with another open. Only `fetchWithAuth`
// and xterm stand in; `./TerminalWorkspace.test.tsx` covers the rest.

const written = vi.hoisted(() => [] as string[]);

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

const OPENED = terminal('term_1', 'bash');
const SESSION = `event: session\ndata: ${JSON.stringify(OPENED)}\n\n`;
const ATTACHED = 'event: attached\ndata: {"seq":0}\n\n';
// "hi", base64.
const OUTPUT = 'event: output\ndata: {"seq":1,"data":"aGk="}\n\n';

/** A stream request, its SSE answer written by the test and ended only by it. */
interface Sent {
  request: string;
  end(): void;
}

let sent: Sent[];
let listing: AgentTerminalListApi;
let refusal: unknown;
/** What the answer to an open starts with. */
let openScript: string;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** The streams requested so far: opens and attaches, in order. */
function streams(): string[] {
  return sent.map(({ request }) => request);
}

beforeEach(() => {
  sent = [];
  written.length = 0;
  listing = terminalListing([]);
  refusal = null;
  openScript = SESSION + ATTACHED + OUTPUT;
  const encoder = new TextEncoder();
  vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (_base, path, init = {}) => {
    const request = `${init.method ?? 'GET'} ${path}`;
    if (request.endsWith('/terminals') && request.startsWith('GET')) return json(listing);
    if (/\/(resize|input)$/.test(path)) return new Response(null, { status: 204 });
    if (path.endsWith('/terminals/open') && refusal) return json(refusal, 409);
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

  it('shows a refused open as a refused create was shown, and streams nothing', async () => {
    refusal = {
      detail: {
        error: {
          type: 'workspace_not_ready',
          message: 'The workspace is temporarily locked while the agent prepares or saves it.',
        },
      },
    };

    await openOne();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The workspace is temporarily locked while the agent prepares or saves it.',
    );
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
    expect(streams()).toEqual([]);
    expect(screen.getByRole('button', { name: 'New terminal' })).toBeEnabled();
  });

  it('says an open answered without its terminal failed, in its own words', async () => {
    openScript = ATTACHED + OUTPUT;

    await openOne();

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not create terminal');
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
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
