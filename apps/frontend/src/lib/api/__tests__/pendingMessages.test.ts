import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  conflictCurrent,
  deletePendingMessage,
  editPendingMessage,
  resumeThreadQueue,
  submitThreadMessage,
} from '../pendingMessages';
import * as client from '../client';
import { jsonResponse } from '../responseTestSupport';

const waiting = {
  id: 'apmsg_1',
  thread_id: 'athr_1',
  position: 7,
  state: 'queued',
  revision: 1,
  prompt: 'and then',
};

describe('pending messages api', () => {
  let fetchWithAuth: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    fetchWithAuth = vi.spyOn(client, 'fetchWithAuth');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('trims surrounding whitespace from a prompt before sending it', async () => {
    fetchWithAuth.mockResolvedValue(jsonResponse({ pending: waiting, job: null }, 201));

    await submitThreadMessage('athr_1', { prompt: '\n  please add a test\nand docs  \n' });

    expect(fetchWithAuth).toHaveBeenCalledWith(
      '/v1/agent/threads/athr_1/messages',
      expect.objectContaining({
        body: JSON.stringify({ prompt: 'please add a test\nand docs' }),
      }),
    );
  });

  it('keeps the idempotency key while the response is lost', async () => {
    fetchWithAuth
      .mockRejectedValueOnce(new TypeError('network error'))
      .mockResolvedValueOnce(
        jsonResponse({ pending: null, job: { id: 'ajob_child', state: 'queued' } }, 201),
      );

    await expect(submitThreadMessage('athr_1', { prompt: 'and then' })).rejects.toThrow();
    await expect(submitThreadMessage('athr_1', { prompt: 'and then' })).resolves.toMatchObject({
      job: { id: 'ajob_child' },
    });

    const first = fetchWithAuth.mock.calls[0][1]?.headers as Record<string, string>;
    const second = fetchWithAuth.mock.calls[1][1]?.headers as Record<string, string>;
    expect(second['Idempotency-Key']).toBe(first['Idempotency-Key']);
  });

  it('drops the key once an answer arrives, so the next message is a new one', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(jsonResponse({ pending: waiting, job: null }, 201))
      .mockResolvedValueOnce(jsonResponse({ pending: { ...waiting, id: 'apmsg_2' } }, 201));

    await submitThreadMessage('athr_1', { prompt: 'one' });
    await submitThreadMessage('athr_1', { prompt: 'two' });

    const first = fetchWithAuth.mock.calls[0][1]?.headers as Record<string, string>;
    const second = fetchWithAuth.mock.calls[1][1]?.headers as Record<string, string>;
    expect(second['Idempotency-Key']).not.toBe(first['Idempotency-Key']);
  });

  it('keeps the key of a newer message when an older send answers after it', async () => {
    const committed = new Map<string, { body: string; id: string }>();
    let finishFirst!: () => void;
    let loseSecond = true;
    fetchWithAuth.mockImplementation(async (_path: string, init?: RequestInit) => {
      const key = new Headers(init?.headers).get('Idempotency-Key')!;
      const body = String(init?.body);
      const prior = committed.get(key);
      if (prior && prior.body !== body) {
        return jsonResponse({ detail: { error: { type: 'idempotency_conflict' } } }, 409);
      }
      const saved = prior ?? { body, id: `apmsg_${committed.size + 1}` };
      committed.set(key, saved);
      const answer = jsonResponse({ pending: { ...waiting, id: saved.id }, job: null }, 201);
      if (!prior && JSON.parse(body).prompt === 'first') {
        return new Promise<Response>((resolve) => (finishFirst = () => resolve(answer)));
      }
      if (loseSecond) {
        loseSecond = false;
        throw new TypeError('second response lost after commit');
      }
      return answer;
    });

    const first = submitThreadMessage('athr_late', { prompt: 'first' });
    await expect(submitThreadMessage('athr_late', { prompt: 'second' })).rejects.toThrow(
      'second response lost',
    );
    finishFirst();
    await first;

    const retried = await submitThreadMessage('athr_late', { prompt: 'second' });
    expect(retried.pending?.id).toBe('apmsg_2');
    expect(committed.size).toBe(2);
  });

  it('rotates the key when the server reports different content under it', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { error: { type: 'idempotency_conflict', message: 'different content' } } },
          409,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ pending: waiting, job: null }, 201));

    await expect(
      submitThreadMessage('athr_edited', { prompt: 'edited text' }),
    ).resolves.toMatchObject({ pending: { id: 'apmsg_1' } });

    expect(fetchWithAuth).toHaveBeenCalledTimes(2);
    const first = fetchWithAuth.mock.calls[0][1]?.headers as Record<string, string>;
    const second = fetchWithAuth.mock.calls[1][1]?.headers as Record<string, string>;
    expect(second['Idempotency-Key']).not.toBe(first['Idempotency-Key']);
  });

  describe('a send whose answer was lost, sent again after the composer changed', () => {
    const onLarge = {
      prompt: 'Go on',
      model: 'large',
      model_connection_id: 'mconn_1',
      reasoning_effort: 'auto',
    };
    const turn = { id: 'ajob_1', ...onLarge, reasoning_effort: null, skills: [{ id: 7 }] };
    const conflict = (made?: object) =>
      jsonResponse({ detail: { error: { type: 'idempotency_conflict', made } } }, 409);
    const keys = () =>
      fetchWithAuth.mock.calls.map(([, init]: unknown[]) =>
        new Headers((init as RequestInit).headers).get('Idempotency-Key'),
      );

    /** The answer to a message sent on other choices, after one whose answer was lost. */
    async function again(made: object | undefined, request: object = onLarge) {
      fetchWithAuth
        .mockRejectedValueOnce(new TypeError('Load failed'))
        .mockResolvedValueOnce(conflict(made))
        .mockResolvedValue(jsonResponse({ pending: { ...waiting, id: 'apmsg_new' }, job: null }));
      const body = { ...onLarge, ...request };
      await expect(submitThreadMessage('athr_1', body)).rejects.toThrow('Load failed');
      return submitThreadMessage('athr_1', body);
    }

    it.each([
      ['turn', { pending: null, job: turn }, {}],
      ['turn with its skills', { pending: null, job: turn }, { skill_ids: [7] }],
      ['waiting message', { pending: { ...waiting, ...onLarge }, job: null }, {}],
    ])('answers with the %s it made, on the same choices', async (_, made, request) => {
      expect(await again(made, request)).toEqual(made);
      expect(fetchWithAuth).toHaveBeenCalledTimes(2);
    });

    it.each([
      ['model', { ...turn, model: 'small' }],
      ['source', { ...turn, model_connection_id: 'mconn_2' }],
      ['level', { ...turn, reasoning_effort: 'high' }],
      ['skills', { ...turn, skills: [] }],
    ])('says that it arrived with another %s, and sends a new one next', async (_, job) => {
      const made = { pending: null, job };
      await expect(again(made, { skill_ids: [7] })).rejects.toMatchObject({
        code: 'message_already_arrived',
        details: { made },
      });
      expect(fetchWithAuth).toHaveBeenCalledTimes(2);
      expect((await submitThreadMessage('athr_1', onLarge)).pending?.id).toBe('apmsg_new');
      expect(new Set(keys()).size).toBe(2);
    });

    it('sends nothing and keeps the key while the conflict cannot be read', async () => {
      vi.doMock('../earlierSend', () => Promise.reject(new TypeError('Loading chunk failed')));
      await expect(again({ pending: null, job: turn })).rejects.toMatchObject({ message: '' });
      vi.doUnmock('../earlierSend');
      expect(fetchWithAuth).toHaveBeenCalledTimes(2);
      await submitThreadMessage('athr_1', onLarge);
      expect(new Set(keys()).size).toBe(1);
    });

    it('is sent under a new key when the key made another message', async () => {
      expect((await again(undefined)).pending?.id).toBe('apmsg_new');
      expect(new Set(keys()).size).toBe(2);
    });

    it('keeps no text in the browser', async () => {
      const kept: string[] = [];
      vi.stubGlobal('sessionStorage', {
        getItem: () => null,
        setItem: (_key: string, value: string) => kept.push(value),
        removeItem: () => {},
      });
      fetchWithAuth.mockRejectedValueOnce(new TypeError('Load failed'));
      await expect(submitThreadMessage('athr_text', onLarge)).rejects.toThrow('Load failed');
      vi.unstubAllGlobals();
      expect(kept).toHaveLength(1);
      expect(kept[0]).not.toContain('Go on');
    });
  });

  it('keeps a caller-owned key across lost and successful responses', async () => {
    fetchWithAuth
      .mockRejectedValueOnce(new TypeError('network error'))
      .mockResolvedValueOnce(jsonResponse({ pending: waiting, job: null }, 201))
      .mockResolvedValueOnce(jsonResponse({ pending: waiting, job: null }, 201));
    const options = { requestId: 'review-operation' };

    await expect(
      submitThreadMessage('athr_review', { prompt: 'review changes' }, options),
    ).rejects.toThrow('network error');
    await submitThreadMessage('athr_review', { prompt: 'review changes' }, options);
    await submitThreadMessage('athr_review', { prompt: 'review changes' }, options);

    expect(fetchWithAuth).toHaveBeenCalledTimes(3);
    for (const call of fetchWithAuth.mock.calls) {
      expect(call[1]?.headers).toMatchObject({ 'Idempotency-Key': 'review-operation' });
    }
  });

  it('sends the idle and latest-turn preconditions and surfaces a stale refusal without retrying', async () => {
    fetchWithAuth.mockResolvedValueOnce(
      jsonResponse(
        {
          detail: {
            error: { type: 'conversation_changed', message: 'The conversation changed' },
          },
        },
        409,
      ),
    );
    const body = {
      prompt: 'Watch the PR and merge',
      require_idle: true,
      expected_latest_job_id: 'ajob_latest',
    };
    const options = { requestId: 'watch-pr:v2:athr_guarded:ajob_latest' };

    await expect(submitThreadMessage('athr_guarded', body, options)).rejects.toMatchObject({
      code: 'conversation_changed',
      statusCode: 409,
    });

    expect(fetchWithAuth).toHaveBeenCalledTimes(1);
    expect(fetchWithAuth).toHaveBeenCalledWith(
      '/v1/agent/threads/athr_guarded/messages',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({ 'Idempotency-Key': options.requestId }),
        body: JSON.stringify(body),
      }),
    );
  });

  it('gives a refused session reset words of its own, sent or saved', async () => {
    const refusal = () =>
      jsonResponse(
        { detail: { error: { type: 'session_reset_refused', message: 'The service says no' } } },
        400,
      );
    fetchWithAuth.mockImplementation(async () => refusal());

    const wording = { code: 'session_reset_refused', wording: 'queue.sessionReset' };
    await expect(submitThreadMessage('athr_reset', { prompt: '/clear' })).rejects.toMatchObject(
      wording,
    );
    await expect(
      editPendingMessage('athr_reset', 'apmsg_1', 1, { state: 'queued', prompt: '/new' }),
    ).rejects.toMatchObject(wording);
  });

  it('does not rotate a caller-owned key after an idempotency conflict', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { error: { type: 'idempotency_conflict', message: 'different content' } } },
          409,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ pending: waiting, job: null }, 201));
    const options = { requestId: 'review-conflict-operation' };

    await expect(
      submitThreadMessage('athr_review_conflict', { prompt: 'review changes' }, options),
    ).rejects.toMatchObject({ code: 'idempotency_conflict' });
    expect(fetchWithAuth).toHaveBeenCalledTimes(1);
    await submitThreadMessage('athr_review_conflict', { prompt: 'review changes' }, options);

    for (const call of fetchWithAuth.mock.calls) {
      expect(call[1]?.headers).toMatchObject({ 'Idempotency-Key': 'review-conflict-operation' });
    }
  });

  it('leaves an ordinary pending message key untouched by caller-owned sends', async () => {
    fetchWithAuth
      .mockRejectedValueOnce(new TypeError('network error'))
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { error: { type: 'idempotency_conflict', message: 'different content' } } },
          409,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ pending: waiting, job: null }, 201))
      .mockResolvedValueOnce(jsonResponse({ pending: waiting, job: null }, 201));

    await expect(
      submitThreadMessage('athr_separate_keys', { prompt: 'ordinary message' }),
    ).rejects.toThrow('network error');
    await expect(
      submitThreadMessage(
        'athr_separate_keys',
        { prompt: 'review changes' },
        { requestId: 'separate-review-operation' },
      ),
    ).rejects.toMatchObject({ code: 'idempotency_conflict' });
    await submitThreadMessage(
      'athr_separate_keys',
      { prompt: 'review changes' },
      { requestId: 'separate-review-operation' },
    );
    await submitThreadMessage('athr_separate_keys', { prompt: 'ordinary message' });

    const keys = fetchWithAuth.mock.calls.map(
      (call: Parameters<typeof client.fetchWithAuth>) =>
        (call[1]?.headers as Record<string, string>)['Idempotency-Key'],
    );
    expect(keys[0]).not.toBe('separate-review-operation');
    expect(keys).toEqual([
      keys[0],
      'separate-review-operation',
      'separate-review-operation',
      keys[0],
    ]);
  });

  it('edits at the revision read, and a refusal carries the message as it is now', async () => {
    const current = { ...waiting, revision: 2, prompt: 'from the other tab' };
    fetchWithAuth.mockResolvedValueOnce(
      jsonResponse(
        {
          detail: {
            error: { type: 'revision_conflict', message: 'changed', current },
          },
        },
        409,
      ),
    );

    const refused = await editPendingMessage('athr_1', 'apmsg_1', 1, {
      prompt: 'mine',
      state: 'queued',
    }).catch((cause: unknown) => cause);

    expect(conflictCurrent(refused)).toEqual(current);
    expect(fetchWithAuth).toHaveBeenCalledWith(
      '/v1/agent/threads/athr_1/messages/apmsg_1',
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ revision: 1, prompt: 'mine', state: 'queued' }),
      }),
    );
  });

  it('deletes with the revision in the query and continues a paused queue', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(jsonResponse({ pending: null, job: null }))
      .mockResolvedValueOnce(
        jsonResponse({ pending: null, job: { id: 'ajob_next' }, queue_paused_reason: null }),
      );

    await deletePendingMessage('athr_1', 'apmsg_1', 3);
    const resumed = await resumeThreadQueue('athr_1');

    expect(fetchWithAuth.mock.calls[0][0]).toBe(
      '/v1/agent/threads/athr_1/messages/apmsg_1?revision=3',
    );
    expect(fetchWithAuth.mock.calls[0][1]).toMatchObject({ method: 'DELETE' });
    expect(fetchWithAuth.mock.calls[1][0]).toBe('/v1/agent/threads/athr_1/queue/resume');
    expect(resumed.job?.id).toBe('ajob_next');
  });
});
