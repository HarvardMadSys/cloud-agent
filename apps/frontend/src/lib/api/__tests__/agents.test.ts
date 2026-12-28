import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';

import {
  clearAgentGoal,
  connectGitHub,
  connectGitLab,
  createAgentJob,
  forkAgentJob,
  getAgentJobFiles,
  getAgentJobUsage,
  getAgentJobThread,
  listAllAgentThreadEvents,
  listAgentConversations,
  renameAgentJob,
  streamAgentTerminal,
  streamAgentJob,
  writeAgentTerminalInput,
} from '../agents';
import * as client from '../client';
import { contractErrors } from './contract';
import { drawReconnectsAt } from '../reconnectTestSupport';
import { FINISHED, frame, jsonResponse, sseResponse } from '../responseTestSupport';

const forkKey = (init?: RequestInit) => new Headers(init?.headers).get('Idempotency-Key');

describe('agents api', () => {
  let fetchWithAuth: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    fetchWithAuth = vi.spyOn(client, 'fetchWithAuth');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renames a conversation via its job without modifying the prompt', async () => {
    fetchWithAuth.mockResolvedValue(jsonResponse({ thread_id: 'thread-1', title: 'New title' }));
    await expect(renameAgentJob('job/1', 'New title')).resolves.toEqual({
      thread_id: 'thread-1',
      title: 'New title',
    });
    expect(fetchWithAuth).toHaveBeenCalledWith('/v1/agent/jobs/job%2F1/title', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'New title' }),
    });
  });

  it.each([true, false, undefined])(
    'sends the pin filter %s without conflating false with omitted',
    async (pinned) => {
      fetchWithAuth.mockResolvedValue(jsonResponse({ conversations: [], next_cursor: null }));
      await listAgentConversations({ pinned });
      expect(fetchWithAuth).toHaveBeenCalledWith(
        `/v1/agent/conversations?limit=50${pinned === undefined ? '' : `&pinned=${pinned}`}`,
        { signal: undefined },
      );
    },
  );

  it('forwards cancellation for conversation reads without changing query filters', async () => {
    const controller = new AbortController();
    fetchWithAuth.mockImplementation(
      (_path: string, init?: RequestInit) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(controller.signal.reason), {
            once: true,
          });
        }),
    );
    const request = listAgentConversations(
      { q: 'fix bugs', repo: 'owner/repo', includeArchived: true, cursor: 'next', limit: 200 },
      controller.signal,
    );
    const cancellation = expect(request).rejects.toMatchObject({ name: 'AbortError' });
    controller.abort();
    await cancellation;
    expect(fetchWithAuth).toHaveBeenCalledWith(
      '/v1/agent/conversations?limit=200&q=fix+bugs&repo=owner%2Frepo&include_archived=true&cursor=next',
      { signal: controller.signal },
    );
  });

  it('treats a 404 as unavailable while preserving real API failures', async () => {
    fetchWithAuth.mockResolvedValue(jsonResponse({ detail: 'Not Found' }, 404));
    expect(await getAgentJobUsage('ajob_1')).toBeNull();
    fetchWithAuth.mockResolvedValue(jsonResponse({ detail: 'Unavailable' }, 503));
    await expect(getAgentJobUsage('ajob_1')).rejects.toMatchObject({ statusCode: 503 });
  });

  it('reads a conversation event log from a held position to its end', async () => {
    fetchWithAuth.mockResolvedValueOnce(
      jsonResponse({ events: [{ id: 43 }], next_cursor: 43, has_more: false }),
    );

    const events = await listAllAgentThreadEvents('job/one', { after: 42 });

    expect(events).toEqual([{ id: 43 }]);
    expect(fetchWithAuth).toHaveBeenCalledOnce();
    expect(fetchWithAuth).toHaveBeenCalledWith(
      '/v1/agent/jobs/job%2Fone/thread/events?after=42&limit=1000',
      undefined,
    );
  });

  it('publishes each page in turn and forwards cancellation to every page', async () => {
    const first = Array.from({ length: 1000 }, (_, index) => ({ id: index + 1 }));
    const last = { id: 1001 };
    fetchWithAuth
      .mockResolvedValueOnce(jsonResponse({ events: first, next_cursor: 1000, has_more: true }))
      .mockResolvedValueOnce(jsonResponse({ events: [last], next_cursor: 1001, has_more: false }));
    const controller = new AbortController();
    const onPage = vi.fn();
    const result = await listAllAgentThreadEvents('job/one', { signal: controller.signal, onPage });
    expect(onPage).toHaveBeenCalledTimes(2);
    expect(onPage.mock.calls[0][0]).toEqual(first);
    expect(onPage.mock.calls[1][0]).toEqual([last]);
    expect(result).toEqual([...first, last]);
    expect(fetchWithAuth).toHaveBeenNthCalledWith(
      1,
      '/v1/agent/jobs/job%2Fone/thread/events?after=0&limit=1000',
      { signal: controller.signal },
    );
    expect(fetchWithAuth).toHaveBeenNthCalledWith(
      2,
      '/v1/agent/jobs/job%2Fone/thread/events?after=1000&limit=1000',
      { signal: controller.signal },
    );
  });

  it('stops fetching further activity pages when the reader is cancelled', async () => {
    const first = Array.from({ length: 1000 }, (_, index) => ({ id: index + 1 }));
    fetchWithAuth.mockResolvedValue(
      jsonResponse({ events: first, next_cursor: 1000, has_more: true }),
    );
    const controller = new AbortController();
    const onPage = vi.fn(() => controller.abort());
    await expect(
      listAllAgentThreadEvents('job', { signal: controller.signal, onPage }),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetchWithAuth).toHaveBeenCalledOnce();
    expect(onPage).toHaveBeenCalledOnce();
  });

  it('does not publish an in-flight page after cancellation even if transport ignores abort', async () => {
    let answer!: (response: Response) => void;
    fetchWithAuth.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const controller = new AbortController();
    const onPage = vi.fn();
    const pending = listAllAgentThreadEvents('job', { signal: controller.signal, onPage });
    const outcome = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    controller.abort();
    answer(jsonResponse({ events: [{ id: 1 }], next_cursor: 1, has_more: false }));
    await outcome;
    expect(onPage).not.toHaveBeenCalled();
    expect(fetchWithAuth).toHaveBeenCalledOnce();
  });

  it('does not fetch history for an already cancelled reader', async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(
      listAllAgentThreadEvents('job', { signal: controller.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetchWithAuth).not.toHaveBeenCalled();
  });

  it('keeps the fork idempotency key while an ambiguous request is retryable', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: {
              error: { type: 'sandbox_host_unavailable', message: 'host unavailable' },
            },
          },
          503,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ id: 'ajob_recovered', state: 'succeeded' }));

    await expect(forkAgentJob('job/retryable')).rejects.toThrow();
    await expect(forkAgentJob('job/retryable')).resolves.toMatchObject({ id: 'ajob_recovered' });

    const firstKey = forkKey(fetchWithAuth.mock.calls[0][1]);
    const secondKey = forkKey(fetchWithAuth.mock.calls[1][1]);
    expect(secondKey).toBe(firstKey);
  });

  it('keeps side chat recovery separate from another fork of the same anchor', async () => {
    fetchWithAuth
      .mockRejectedValueOnce(new Error('Response lost'))
      .mockResolvedValueOnce(jsonResponse({ id: 'manual-fork', state: 'succeeded' }))
      .mockResolvedValueOnce(jsonResponse({ id: 'side-recovered', state: 'succeeded' }));
    const options = { requestId: 'side-chat-operation' };
    await expect(forkAgentJob('shared-anchor', options)).rejects.toThrow('Response lost');
    await forkAgentJob('shared-anchor');
    await expect(forkAgentJob('shared-anchor', options)).resolves.toMatchObject({
      id: 'side-recovered',
    });
    const keys = fetchWithAuth.mock.calls.map((call: Parameters<typeof client.fetchWithAuth>) =>
      forkKey(call[1]),
    );
    expect(keys[0]).not.toBe(keys[1]);
    expect(keys[2]).toBe(keys[0]);
  });

  it('rotates the fork idempotency key after a durably failed saga', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: {
              error: { type: 'native_fork_failed', message: 'reconciled as failed' },
            },
          },
          409,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ id: 'ajob_retried', state: 'succeeded' }));

    await expect(forkAgentJob('job/failed')).rejects.toThrow();
    await expect(forkAgentJob('job/failed')).resolves.toMatchObject({ id: 'ajob_retried' });

    const firstKey = forkKey(fetchWithAuth.mock.calls[0][1]);
    const secondKey = forkKey(fetchWithAuth.mock.calls[1][1]);
    expect(secondKey).not.toBe(firstKey);
  });

  it('leaves an explicit fork operation ID under the caller’s control after any receipt', async () => {
    const options = { requestId: 'persisted-side-chat-operation' };
    fetchWithAuth
      .mockResolvedValueOnce(jsonResponse({ id: 'committed-child' }))
      .mockResolvedValueOnce(
        jsonResponse({ detail: { error: { type: 'native_fork_failed', message: 'Failed' } } }, 409),
      )
      .mockResolvedValueOnce(jsonResponse({ id: 'committed-child' }));
    await forkAgentJob('anchor', options);
    await expect(forkAgentJob('anchor', options)).rejects.toThrow('Failed');
    await forkAgentJob('anchor', options);
    expect(
      fetchWithAuth.mock.calls.map((call: Parameters<typeof client.fetchWithAuth>) =>
        forkKey(call[1]),
      ),
    ).toEqual([options.requestId, options.requestId, options.requestId]);
  });

  it('reads the answer of a fork from the stream it is sent while the files are copied', async () => {
    const answered = (status: number, body: object) =>
      sseResponse([
        'event: progress\ndata: {"state":"making"}\n\n',
        ': keepalive\n\n',
        `event: answer\ndata: ${JSON.stringify({ status, body })}\n\n`,
      ]);
    const busy = { detail: { error: { type: 'sandbox_host_unavailable', message: 'Not now.' } } };
    fetchWithAuth
      .mockResolvedValueOnce(answered(503, busy))
      .mockResolvedValueOnce(answered(201, { id: 'streamed-child' }));
    // An answer of the service: it is not taken for an edge proxy's page and sent again.
    await expect(forkAgentJob('streamed')).rejects.toThrow('Not now.');
    expect(fetchWithAuth).toHaveBeenCalledTimes(1);
    await expect(forkAgentJob('streamed')).resolves.toMatchObject({ id: 'streamed-child' });
  });

  it('marks a side chat’s fork as one, and asks nothing of an ordinary fork', async () => {
    fetchWithAuth.mockImplementation(async () => jsonResponse({ id: 'child' }));
    await forkAgentJob('anchor', { requestId: 'side-operation', sideChat: true });
    await forkAgentJob('anchor', { requestId: 'manual-operation' });
    const [side, manual] = fetchWithAuth.mock.calls.map(
      (call: Parameters<typeof client.fetchWithAuth>) => call[1],
    );
    expect(side?.method).toBe('POST');
    expect(Object.fromEntries(new Headers(side?.headers))).toEqual({
      accept: 'text/event-stream',
      'content-type': 'application/json',
      'idempotency-key': 'side-operation',
    });
    expect(JSON.parse(side?.body as string)).toEqual({ side_chat: true });
    expect([manual?.method, manual?.body]).toEqual(['POST', undefined]);
    expect(Object.fromEntries(new Headers(manual?.headers))).toEqual({
      accept: 'text/event-stream',
      'idempotency-key': 'manual-operation',
    });
  });

  it('marks an Edit & rewind as one, under a key of its own', async () => {
    fetchWithAuth
      .mockRejectedValueOnce(new Error('Response lost'))
      .mockImplementation(async () => jsonResponse({ id: 'child' }));
    await expect(forkAgentJob('rewind-anchor')).rejects.toThrow('Response lost');
    await forkAgentJob('rewind-anchor', { rewind: true });
    const [fork, rewind] = fetchWithAuth.mock.calls.map(
      (call: Parameters<typeof client.fetchWithAuth>) => call[1],
    );
    expect(JSON.parse(rewind?.body as string)).toEqual({ rewind: true });
    expect(new Headers(rewind?.headers).get('Content-Type')).toBe('application/json');
    const keys = [fork, rewind].map(forkKey);
    expect(keys[1]).not.toBe(keys[0]);
  });

  it('asks for a copy of the files, under a key of its own', async () => {
    fetchWithAuth
      .mockRejectedValueOnce(new Error('Response lost'))
      .mockImplementation(async () => jsonResponse({ id: 'child' }));
    await expect(forkAgentJob('own-anchor', { workspace: 'shared' })).rejects.toThrow();
    await forkAgentJob('own-anchor', { workspace: 'own' });
    const [shared, own] = fetchWithAuth.mock.calls.map(
      (call: Parameters<typeof client.fetchWithAuth>) => call[1],
    );
    expect(JSON.parse(own?.body as string)).toEqual({ workspace: 'own' });
    const keys = [shared, own].map(forkKey);
    expect(keys[1]).not.toBe(keys[0]);
  });

  it.each([
    ['github', connectGitHub],
    ['gitlab', connectGitLab],
  ] as const)('completes a %s OAuth connection with its state', async (provider, connect) => {
    fetchWithAuth.mockResolvedValue(jsonResponse({ provider, connected: true }));

    await connect('oauth-code', 'signed-state');

    expect(fetchWithAuth).toHaveBeenCalledWith(
      `/v1/agent/integrations/${provider}/connect`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ code: 'oauth-code', state: 'signed-state' }),
      }),
    );
  });

  it('browses a job workspace with an encoded relative path', async () => {
    fetchWithAuth.mockResolvedValue(
      jsonResponse({ path: 'src/a file.ts', kind: 'file', content: 'x', size: 1 }),
    );

    await getAgentJobFiles('job/one', 'src/a file.ts');

    expect(fetchWithAuth).toHaveBeenCalledWith(
      '/v1/agent/jobs/job%2Fone/files?path=src%2Fa+file.ts',
      undefined,
    );
  });

  it('uses a lower advertised input limit while preserving complete UTF-8 characters', async () => {
    fetchWithAuth.mockResolvedValue(new Response(null, { status: 204 }));
    const pasted = `${'a'.repeat(1023)}λ🙂${'z'.repeat(1024)}`;
    await writeAgentTerminalInput('job-1', 'term-1', pasted, 1024);
    const decoded = fetchWithAuth.mock.calls.map((call: unknown[]) => {
      const init = call[1] as RequestInit;
      const encoded = (JSON.parse(String(init.body)) as { data: string }).data;
      const bytes = Uint8Array.from(Buffer.from(encoded, 'base64'));
      expect(bytes.byteLength).toBeLessThanOrEqual(1024);
      return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    });
    expect(decoded.join('')).toBe(pasted);
    expect(fetchWithAuth).toHaveBeenCalledTimes(3);
  });

  it('streams terminal output and exit frames from an explicit resume cursor', async () => {
    fetchWithAuth.mockResolvedValue(
      sseResponse([
        'event: reset\ndata: {"seq":8,"reason":"output_truncated"}\n\n',
        'event: output\ndata: {"seq":9,"data":"aGk="}\n\n',
        'event: exit\ndata: {"seq":10,"exit_code":0}\n\n',
      ]),
    );
    const onOutput = vi.fn();
    const onReset = vi.fn();
    const onExit = vi.fn();

    await streamAgentTerminal('job/one', 'term/1', {
      onAttached: vi.fn(),
      after: 7,
      onOutput,
      onReset,
      onExit,
    });

    expect(fetchWithAuth).toHaveBeenCalledWith(
      '/v1/agent/jobs/job%2Fone/terminals/term%2F1/stream?after=7',
      { headers: { Accept: 'text/event-stream' }, signal: expect.any(AbortSignal) },
    );
    expect(onReset).toHaveBeenCalledWith({ seq: 8, reason: 'output_truncated' });
    expect(onOutput).toHaveBeenCalledWith({ seq: 9, data: 'aGk=' });
    expect(onExit).toHaveBeenCalledWith({ seq: 10, exit_code: 0 });
  });

  it('resumes a dropped terminal stream without replaying output', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(
        sseResponse([
          'event: broken\ndata: {nope}\n\n',
          'event: output\ndata: {"seq":8,"data":"YQ=="}\n\n',
        ]),
      )
      .mockResolvedValueOnce(
        sseResponse([
          'event: output\ndata: {"seq":8,"data":"YQ=="}\n\n',
          'event: output\ndata: {"seq":9,"data":"Yg=="}\n\n',
          'event: exit\ndata: {"seq":10,"exit_code":0}\n\n',
        ]),
      );
    const onOutput = vi.fn();

    await streamAgentTerminal('job-1', 'term-1', {
      onAttached: vi.fn(),
      after: 7,
      onOutput,
      onReset: vi.fn(),
      onExit: vi.fn(),
    });

    expect(onOutput.mock.calls.map(([event]) => event.seq)).toEqual([8, 9]);
    expect(fetchWithAuth).toHaveBeenNthCalledWith(
      2,
      '/v1/agent/jobs/job-1/terminals/term-1/stream?after=8',
      expect.any(Object),
    );
  });

  it.each([429, 503])(
    'recovers from a terminal attach HTTP %i with backoff and the last output cursor',
    async (status) => {
      vi.useFakeTimers();
      drawReconnectsAt(1);
      try {
        fetchWithAuth
          .mockResolvedValueOnce(sseResponse(['event: output\ndata: {"seq":8,"data":"YQ=="}\n\n']))
          .mockResolvedValueOnce(jsonResponse({ detail: 'temporarily unavailable' }, status))
          .mockResolvedValueOnce(
            sseResponse([
              'event: output\ndata: {"seq":8,"data":"YQ=="}\n\n',
              'event: output\ndata: {"seq":9,"data":"Yg=="}\n\n',
              'event: exit\ndata: {"seq":10,"exit_code":0}\n\n',
            ]),
          );
        const onOutput = vi.fn();
        const onExit = vi.fn();
        const stream = streamAgentTerminal('job-1', 'term-1', {
          onAttached: vi.fn(),
          after: 7,
          onOutput,
          onReset: vi.fn(),
          onExit,
        });

        await vi.advanceTimersByTimeAsync(99);
        expect(fetchWithAuth).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(1);
        expect(fetchWithAuth).toHaveBeenCalledTimes(2);
        await vi.advanceTimersByTimeAsync(199);
        expect(fetchWithAuth).toHaveBeenCalledTimes(2);
        await vi.advanceTimersByTimeAsync(1);
        await expect(stream).resolves.toBeUndefined();

        expect(fetchWithAuth).toHaveBeenCalledTimes(3);
        for (const request of fetchWithAuth.mock.calls.slice(1)) {
          expect(request[0]).toBe('/v1/agent/jobs/job-1/terminals/term-1/stream?after=8');
        }
        expect(onOutput.mock.calls.map(([event]) => event.seq)).toEqual([8, 9]);
        expect(onExit).toHaveBeenCalledOnce();
      } finally {
        vi.useRealTimers();
      }
    },
  );

  it('waits out a terminal refusal’s Retry-After, then draws the rest at random', async () => {
    vi.useFakeTimers();
    drawReconnectsAt(0);
    try {
      fetchWithAuth.mockResolvedValue(
        new Response('{}', { status: 503, headers: { 'Retry-After': '30' } }),
      );
      const stop = new AbortController();
      const stream = streamAgentTerminal('job-1', 'term-1', {
        onAttached: vi.fn(),
        signal: stop.signal,
        onOutput: vi.fn(),
        onReset: vi.fn(),
        onExit: vi.fn(),
      });
      await vi.advanceTimersByTimeAsync(30_049);
      expect(fetchWithAuth).toHaveBeenCalledOnce();
      await vi.advanceTimersByTimeAsync(1);
      expect(fetchWithAuth).toHaveBeenCalledTimes(2);
      stop.abort();
      await stream;
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([404])('does not retry a permanent terminal attach HTTP %i', async (status) => {
    vi.useFakeTimers();
    try {
      fetchWithAuth.mockResolvedValue(jsonResponse({ detail: 'terminal unavailable' }, status));

      await expect(
        streamAgentTerminal('job-1', 'term-1', {
          onAttached: vi.fn(),
          onOutput: vi.fn(),
          onReset: vi.fn(),
          onExit: vi.fn(),
        }),
      ).rejects.toMatchObject({ statusCode: status });

      expect(fetchWithAuth).toHaveBeenCalledOnce();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([503])('cleans up a pending terminal HTTP %i retry on abort', async (status) => {
    vi.useFakeTimers();
    try {
      fetchWithAuth.mockResolvedValue(jsonResponse({ detail: 'temporarily unavailable' }, status));
      const controller = new AbortController();
      const stream = streamAgentTerminal('job-1', 'term-1', {
        onAttached: vi.fn(),
        signal: controller.signal,
        onOutput: vi.fn(),
        onReset: vi.fn(),
        onExit: vi.fn(),
      });

      await vi.advanceTimersByTimeAsync(0);
      expect(vi.getTimerCount()).toBe(1);
      controller.abort();
      await expect(stream).resolves.toBeUndefined();
      expect(vi.getTimerCount()).toBe(0);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(fetchWithAuth).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });

  it('reports where history ends without moving the resume cursor', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(
        sseResponse([
          'event: attached\ndata: {"seq":9}\n\n',
          'event: output\ndata: {"seq":8,"data":"YQ=="}\n\n',
        ]),
      )
      .mockResolvedValueOnce(
        sseResponse([
          'event: attached\ndata: {"seq":12}\n\n',
          'event: output\ndata: {"seq":9,"data":"Yg=="}\n\n',
          'event: exit\ndata: {"seq":10,"exit_code":0}\n\n',
        ]),
      );
    const onAttached = vi.fn();
    const onOutput = vi.fn();

    await streamAgentTerminal('job-1', 'term-1', {
      after: 7,
      onAttached,
      onOutput,
      onReset: vi.fn(),
      onExit: vi.fn(),
    });

    expect(onAttached.mock.calls.map(([event]) => event.seq)).toEqual([9, 12]);
    expect(onOutput.mock.calls.map(([event]) => event.seq)).toEqual([8, 9]);
    expect(fetchWithAuth).toHaveBeenNthCalledWith(
      2,
      '/v1/agent/jobs/job-1/terminals/term-1/stream?after=8',
      expect.any(Object),
    );
  });

  it('sends binary terminal input byte for byte', async () => {
    fetchWithAuth.mockResolvedValue(new Response(null, { status: 204 }));
    // An X10 mouse report: not valid UTF-8.
    const report = Uint8Array.from([0x1b, 0x5b, 0x4d, 0x20, 0xa1, 0xbb]);

    await writeAgentTerminalInput('job-1', 'term-1', report);

    const init = fetchWithAuth.mock.calls[0][1] as RequestInit;
    const encoded = (JSON.parse(String(init.body)) as { data: string }).data;
    expect(Array.from(Buffer.from(encoded, 'base64'))).toEqual(Array.from(report));
  });

  it('splits long binary input that looks like UTF-8 continuation bytes', async () => {
    fetchWithAuth.mockResolvedValue(new Response(null, { status: 204 }));
    const bytes = new Uint8Array(10).fill(0x80);

    await writeAgentTerminalInput('job-1', 'term-1', bytes, 4);

    const sent = fetchWithAuth.mock.calls.map((call: unknown[]) => {
      const init = call[1] as RequestInit;
      const encoded = (JSON.parse(String(init.body)) as { data: string }).data;
      return Array.from(Buffer.from(encoded, 'base64'));
    });
    expect(sent.map((chunk: number[]) => chunk.length)).toEqual([4, 4, 2]);
    expect(sent.flat()).toEqual(Array.from(bytes));
  });

  it('advances the resume cursor when a truncated-output reset is received', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(
        sseResponse(['event: reset\ndata: {"seq":8,"reason":"output_truncated"}\n\n']),
      )
      .mockResolvedValueOnce(
        sseResponse([
          'event: output\ndata: {"seq":9,"data":"YQ=="}\n\n',
          'event: exit\ndata: {"seq":10,"exit_code":0}\n\n',
        ]),
      );
    const onReset = vi.fn();

    await streamAgentTerminal('job-1', 'term-1', {
      onAttached: vi.fn(),
      after: 7,
      onOutput: vi.fn(),
      onReset,
      onExit: vi.fn(),
    });

    expect(onReset).toHaveBeenCalledOnce();
    expect(fetchWithAuth).toHaveBeenNthCalledWith(
      2,
      '/v1/agent/jobs/job-1/terminals/term-1/stream?after=8',
      expect.any(Object),
    );
  });

  it('keeps reconnecting with capped backoff until it is aborted', async () => {
    vi.useFakeTimers();
    try {
      fetchWithAuth.mockRejectedValue(new Error('offline'));
      const controller = new AbortController();
      const stream = streamAgentTerminal('job-1', 'term-1', {
        onAttached: vi.fn(),
        signal: controller.signal,
        onOutput: vi.fn(),
        onReset: vi.fn(),
        onExit: vi.fn(),
      });

      for (let attempt = 0; attempt < 8; attempt += 1) {
        await vi.advanceTimersToNextTimerAsync();
      }
      expect(fetchWithAuth.mock.calls.length).toBeGreaterThan(7);
      controller.abort();
      await vi.runAllTimersAsync();
      await expect(stream).resolves.toBeUndefined();
    } finally {
      vi.useRealTimers();
    }
  });

  it('treats a missing thread as an old standalone job', async () => {
    fetchWithAuth.mockResolvedValue(jsonResponse({ detail: 'not found' }, 404));
    await expect(getAgentJobThread('ajob_old')).resolves.toBeNull();
  });

  it('trims the task prompt and sends one idempotency key per pending submission, dropped on success', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(jsonResponse({ id: 'ajob_new', state: 'queued' }, 201))
      .mockResolvedValueOnce(jsonResponse({ id: 'ajob_newer', state: 'queued' }, 201));

    await createAgentJob({
      repo: 'owner/name',
      task_prompt: '\n  fix it\nthen test it  \n',
      model: 'glm-5.1',
    });
    await createAgentJob({ repo: 'owner/name', task_prompt: 'fix it again', model: 'glm-5.1' });

    expect(fetchWithAuth).toHaveBeenNthCalledWith(
      1,
      '/v1/agent/jobs',
      expect.objectContaining({
        body: JSON.stringify({
          repo: 'owner/name',
          task_prompt: 'fix it\nthen test it',
          model: 'glm-5.1',
        }),
      }),
    );
    const first = fetchWithAuth.mock.calls[0][1]?.headers as Record<string, string>;
    const second = fetchWithAuth.mock.calls[1][1]?.headers as Record<string, string>;
    expect(first['Idempotency-Key']).toEqual(expect.any(String));
    expect(second['Idempotency-Key']).not.toBe(first['Idempotency-Key']);
  });

  it('delivers events and the terminal frame', async () => {
    fetchWithAuth.mockResolvedValue(
      sseResponse([frame(1, 'message', { text: 'a' }), frame(2, 'usage', { text: 'b' }), FINISHED]),
    );
    const events: string[] = [];
    const onFinished = vi.fn();
    await streamAgentJob('ajob_1', { onEvent: (e) => events.push(e.event_type), onFinished });
    expect(events).toEqual(['message', 'usage']);
    expect(onFinished).toHaveBeenCalledWith({ state: 'succeeded', published_pr_url: 'u' });
  });

  it('parses frames split across chunk boundaries', async () => {
    const whole = frame(1, 'message', { text: 'split' }) + FINISHED;
    const cut = Math.floor(whole.length / 3);
    fetchWithAuth.mockResolvedValue(
      sseResponse([whole.slice(0, cut), whole.slice(cut, cut * 2), whole.slice(cut * 2)]),
    );
    const events: number[] = [];
    await streamAgentJob('ajob_1', { onEvent: (e) => events.push(e.id) });
    expect(events).toEqual([1]);
  });

  it('resumes from the last id after a mid-stream drop, with no gap or duplicate', async () => {
    // As the server's stream cap ends it.
    fetchWithAuth
      .mockResolvedValueOnce(sseResponse([frame(1, 'message', {}), frame(2, 'message', {})]))
      .mockResolvedValueOnce(sseResponse([frame(3, 'message', {}), FINISHED]));

    const seen: number[] = [];
    await streamAgentJob('ajob_1', { onEvent: (e) => seen.push(e.id) });

    expect(seen).toEqual([1, 2, 3]);
    const secondUrl = fetchWithAuth.mock.calls[1][0] as string;
    expect(secondUrl).toContain('after=2');
  });

  it('reports each connection the server accepts before its frames, and no refused one', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(sseResponse([frame(1, 'message', {})]))
      .mockResolvedValueOnce(sseResponse([frame(2, 'message', {}), FINISHED]))
      .mockResolvedValueOnce(jsonResponse({ detail: 'unavailable' }, 503));
    const seen: string[] = [];
    const record = {
      onOpen: () => seen.push('open'),
      onEvent: (e: { id: number }) => seen.push(`${e.id}`),
    };

    await streamAgentJob('ajob_1', record);
    expect(seen).toEqual(['open', '1', 'open', '2']);

    seen.length = 0;
    await streamAgentJob('ajob_1', { ...record, onError: () => seen.push('error') });
    expect(seen).toEqual(['error']);
  });

  it('starts from an explicit resume point', async () => {
    fetchWithAuth.mockResolvedValue(sseResponse([FINISHED]));
    await streamAgentJob('ajob_1', { onEvent: () => {}, lastEventId: 42 });
    expect(fetchWithAuth.mock.calls[0][0]).toContain('after=42');
  });

  it('ignores keepalive comment frames', async () => {
    fetchWithAuth.mockResolvedValue(
      sseResponse([': keepalive\n\n', frame(1, 'message', {}), FINISHED]),
    );
    const seen: number[] = [];
    await streamAgentJob('ajob_1', { onEvent: (e) => seen.push(e.id) });
    expect(seen).toEqual([1]);
  });

  it('drops an unparsable frame instead of ending the stream', async () => {
    fetchWithAuth.mockResolvedValue(
      sseResponse(['id: 1\nevent: message\ndata: {not json\n\n', frame(2, 'usage', {}), FINISHED]),
    );
    const seen: string[] = [];
    await streamAgentJob('ajob_1', { onEvent: (e) => seen.push(e.event_type) });
    expect(seen).toEqual(['usage']);
  });

  it('stops immediately when aborted', async () => {
    const controller = new AbortController();
    controller.abort();
    await streamAgentJob('ajob_1', { onEvent: () => {}, signal: controller.signal });
    expect(fetchWithAuth).not.toHaveBeenCalled();
  });

  it('clears only the goal revision its owner confirmed', async () => {
    fetchWithAuth.mockResolvedValue(
      jsonResponse({ thread_id: 'thread-1', cleared: true, revision: 8 }),
    );
    await clearAgentGoal('thread-1', 7);
    const body = JSON.stringify({ revision: 7 });
    expect(fetchWithAuth).toHaveBeenLastCalledWith('/v1/agent/threads/thread-1/goal', {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body,
    });
    expect(contractErrors('DELETE', '/v1/agent/threads/thread-1/goal', body)).toEqual([]);
  });
});
