// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { CreateAgentJobRequest } from '../agents';
import { jsonResponse } from '../responseTestSupport';

const transport = vi.hoisted(() => ({
  fetchWithAuth: vi.fn<(typeof import('../client'))['fetchWithAuth']>(),
}));

vi.mock('../client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../client')>()),
  fetchWithAuth: transport.fetchWithAuth,
}));

const request: CreateAgentJobRequest = {
  repo: 'owner/repo',
  task_prompt: 'Add regression coverage',
  model: 'glm-5.1',
};

function requestId(index: number): string {
  const id = new Headers(transport.fetchWithAuth.mock.calls[index][1]?.headers).get(
    'Idempotency-Key',
  );
  expect(id).toEqual(expect.any(String));
  expect(id).not.toBe('');
  return id!;
}

beforeEach(() => {
  vi.resetModules();
  transport.fetchWithAuth.mockReset();
  sessionStorage.clear();
});

afterEach(() => {
  sessionStorage.clear();
});

describe('job submission recovery', () => {
  it.each([false, true])(
    'preserves a newer submission receipt after an older response (reload: %s)',
    async (reload) => {
      const { createAgentJob } = await import('../agents');
      const committed = new Map<string, { body: string; id: string }>();
      let finishFirst!: () => void;
      let loseSecondResponse = true;
      let secondId: string | undefined;
      transport.fetchWithAuth.mockImplementation(async (_path, init) => {
        const key = new Headers(init?.headers).get('Idempotency-Key')!;
        const body = String(init?.body);
        const prior = committed.get(key);
        if (prior && prior.body !== body) {
          return jsonResponse(
            { detail: { error: { type: 'idempotency_conflict', message: 'Different content' } } },
            409,
          );
        }
        const saved = prior ?? { body, id: `job-${committed.size + 1}` };
        committed.set(key, saved);
        if (JSON.parse(body).task_prompt === request.task_prompt && !prior) {
          return new Promise<Response>((resolve) => {
            finishFirst = () => resolve(jsonResponse(saved, 201));
          });
        }
        if (loseSecondResponse) {
          loseSecondResponse = false;
          secondId = saved.id;
          throw new TypeError('Second response lost after commit');
        }
        return jsonResponse(saved, 201);
      });

      const first = createAgentJob(request);
      const second = { ...request, task_prompt: 'A different task' };
      await expect(createAgentJob(second)).rejects.toThrow('Second response lost');
      expect(committed.size).toBe(2);
      finishFirst();
      await first;

      if (reload) vi.resetModules();
      const retryApi = await import('../agents');
      const retried = await retryApi.createAgentJob(second);
      expect(retried.id).toBe(secondId);
      expect(committed.size).toBe(2);
    },
  );

  it('keeps the lost submission of one account for it while another account creates a task', async () => {
    const { createAgentJob } = await import('../agents');
    // The control plane matches a key per account.
    const committed = new Map<string, { body: string; id: string }>();
    let account = 'alice';
    let loseNext = true;
    transport.fetchWithAuth.mockImplementation(async (_path, init) => {
      const key = `${account}:${new Headers(init?.headers).get('Idempotency-Key')}`;
      const body = String(init?.body);
      const saved = committed.get(key) ?? { body, id: `job-${committed.size + 1}` };
      committed.set(key, saved);
      if (loseNext) {
        loseNext = false;
        throw new TypeError('Response lost after commit');
      }
      return jsonResponse(saved, 201);
    });

    await expect(createAgentJob(request, { account: 'alice' })).rejects.toThrow('Response lost');
    account = 'bob';
    await createAgentJob({ ...request, task_prompt: 'Bob task' }, { account: 'bob' });
    account = 'alice';
    const retried = await createAgentJob(request, { account: 'alice' });

    expect(retried.id).toBe('job-1');
    expect(committed.size).toBe(2);
  });

  it.each(['lost response', 'temporary server failure'] as const)(
    'reuses a pending request after a %s without retrying it automatically',
    async (failure) => {
      const { createAgentJob } = await import('../agents');
      if (failure === 'lost response') {
        transport.fetchWithAuth.mockRejectedValueOnce(new TypeError('Response lost'));
      } else {
        transport.fetchWithAuth.mockResolvedValueOnce(
          jsonResponse({ detail: 'Temporarily unavailable' }, 503),
        );
      }
      transport.fetchWithAuth.mockResolvedValueOnce(
        jsonResponse({ id: 'committed-job', state: 'queued' }, 201),
      );

      await expect(createAgentJob(request)).rejects.toThrow();
      expect(transport.fetchWithAuth).toHaveBeenCalledTimes(1);
      await expect(createAgentJob(request)).resolves.toMatchObject({ id: 'committed-job' });

      expect(transport.fetchWithAuth).toHaveBeenCalledTimes(2);
      expect(requestId(1)).toBe(requestId(0));
      expect(transport.fetchWithAuth.mock.calls[1][1]?.body).toBe(
        transport.fetchWithAuth.mock.calls[0][1]?.body,
      );
    },
  );

  describe('while the edge answers for a control plane that is out of reach', () => {
    const edgePage = (status: number) =>
      new Response('<html>Bad Gateway</html>', {
        status,
        headers: { 'Content-Type': 'text/html' },
      });

    beforeEach(() => {
      vi.useFakeTimers();
    });

    afterEach(() => {
      vi.useRealTimers();
    });

    it.each([502, 503])(
      'sends the task again under the same id after an HTTP %i',
      async (status) => {
        const { createAgentJob } = await import('../agents');
        transport.fetchWithAuth
          .mockResolvedValueOnce(edgePage(status))
          .mockResolvedValueOnce(edgePage(status))
          .mockResolvedValueOnce(jsonResponse({ id: 'job-1', state: 'queued' }, 201));

        const created = createAgentJob(request);
        await vi.advanceTimersByTimeAsync(0);
        expect(transport.fetchWithAuth).toHaveBeenCalledTimes(1);
        await vi.runAllTimersAsync();

        await expect(created).resolves.toMatchObject({ id: 'job-1' });
        expect(transport.fetchWithAuth).toHaveBeenCalledTimes(3);
        expect(requestId(1)).toBe(requestId(0));
        expect(requestId(2)).toBe(requestId(0));
      },
    );

    it('gives up after two more tries and keeps the id for the next press', async () => {
      const { createAgentJob } = await import('../agents');
      transport.fetchWithAuth.mockImplementation(async () => edgePage(502));

      const failed = expect(createAgentJob(request)).rejects.toMatchObject({
        code: 'SERVICE_UNAVAILABLE',
        statusCode: 502,
      });
      await vi.runAllTimersAsync();
      await failed;
      expect(transport.fetchWithAuth).toHaveBeenCalledTimes(3);

      transport.fetchWithAuth.mockImplementation(async () => jsonResponse({ id: 'job-1' }, 201));
      await createAgentJob(request);
      expect(requestId(3)).toBe(requestId(0));
    });

    it.each([500, 504])('does not send the task again after an HTTP %i', async (status) => {
      const { createAgentJob } = await import('../agents');
      transport.fetchWithAuth.mockImplementation(async () => edgePage(status));

      const failed = expect(createAgentJob(request)).rejects.toMatchObject({ statusCode: status });
      await vi.runAllTimersAsync();
      await failed;
      expect(transport.fetchWithAuth).toHaveBeenCalledTimes(1);
    });
  });

  it.each(['error', 'detail.error'] as const)(
    'rotates an edited submission only after an explicit %s idempotency conflict',
    async (envelope) => {
      const { createAgentJob } = await import('../agents');
      const error = { type: 'idempotency_conflict', message: 'Different content under this key' };
      const body = envelope === 'error' ? { error } : { detail: { error } };
      transport.fetchWithAuth
        .mockRejectedValueOnce(new TypeError('Response lost'))
        .mockResolvedValueOnce(jsonResponse(body, 409))
        .mockResolvedValueOnce(jsonResponse({ id: 'edited-job', state: 'queued' }, 201));

      await expect(createAgentJob(request)).rejects.toThrow('Response lost');
      const edited = { ...request, task_prompt: 'Add coverage and documentation' };
      await expect(createAgentJob(edited)).resolves.toMatchObject({ id: 'edited-job' });

      expect(transport.fetchWithAuth).toHaveBeenCalledTimes(3);
      expect(requestId(1)).toBe(requestId(0));
      expect(requestId(2)).not.toBe(requestId(1));
      expect(
        transport.fetchWithAuth.mock.calls.map(([, init]) => JSON.parse(init!.body as string)),
      ).toEqual([request, edited, edited]);
    },
  );

  it('keeps the same request after a conflict that does not reject its idempotency key', async () => {
    const { createAgentJob } = await import('../agents');
    transport.fetchWithAuth
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { error: { type: 'job_admission_conflict', message: 'Try again later' } } },
          409,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ id: 'accepted-job', state: 'queued' }, 201));

    await expect(createAgentJob(request)).rejects.toThrow('Try again later');
    expect(transport.fetchWithAuth).toHaveBeenCalledTimes(1);
    await expect(createAgentJob(request)).resolves.toMatchObject({ id: 'accepted-job' });

    expect(transport.fetchWithAuth).toHaveBeenCalledTimes(2);
    expect(requestId(1)).toBe(requestId(0));
  });

  it('recovers a pending request across a page reload and retires it after success', async () => {
    const beforeReload = await import('../agents');
    transport.fetchWithAuth
      .mockRejectedValueOnce(new TypeError('Response lost'))
      .mockResolvedValueOnce(jsonResponse({ id: 'recovered-job', state: 'queued' }, 201))
      .mockResolvedValueOnce(jsonResponse({ id: 'next-job', state: 'queued' }, 201));

    await expect(beforeReload.createAgentJob(request)).rejects.toThrow('Response lost');
    const pendingId = requestId(0);

    vi.resetModules();
    const afterReload = await import('../agents');
    expect(afterReload.createAgentJob).not.toBe(beforeReload.createAgentJob);
    await expect(afterReload.createAgentJob(request)).resolves.toMatchObject({
      id: 'recovered-job',
    });
    expect(requestId(1)).toBe(pendingId);

    vi.resetModules();
    const afterSuccess = await import('../agents');
    await expect(afterSuccess.createAgentJob(request)).resolves.toMatchObject({ id: 'next-job' });
    expect(requestId(2)).not.toBe(pendingId);
    expect(transport.fetchWithAuth).toHaveBeenCalledTimes(3);
  });
});
