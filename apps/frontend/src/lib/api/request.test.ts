import { beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';
import { fetchWithAuth } from './client';
import {
  expectOk,
  getJson,
  getJsonOrNull,
  jsonOrThrowKeeping,
  jsonRequest,
  withQuery,
} from './request';
import { jsonResponse } from './responseTestSupport';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

function refusal(error: Record<string, unknown>, status = 409): Response {
  return jsonResponse({ detail: { error } }, status);
}

async function rejection(promise: Promise<unknown>): Promise<APIError> {
  const error = await promise.then(
    () => undefined,
    (cause: unknown) => cause,
  );
  expect(error).toBeInstanceOf(APIError);
  return error as APIError;
}

beforeEach(() => {
  vi.mocked(fetchWithAuth).mockReset();
});

describe('withQuery', () => {
  it('names each parameter that is set, false included, and an array once per item', () => {
    const params = { q: '', cursor: null, limit: 0, archived: false, id: ['a b', 'c'] };
    expect(withQuery('/v1/x', { ...params, state: undefined })).toBe(
      '/v1/x?limit=0&archived=false&id=a+b&id=c',
    );
    expect(withQuery('/v1/x', { q: undefined })).toBe('/v1/x');
  });
});

describe('getJsonOrNull', () => {
  it('reads null for a 404 and raises any other refusal', async () => {
    vi.mocked(fetchWithAuth).mockResolvedValueOnce(jsonResponse({}, 404));
    await expect(getJsonOrNull('/v1/x')).resolves.toBeNull();
    vi.mocked(fetchWithAuth).mockResolvedValueOnce(jsonResponse({}, 503));
    await expect(getJsonOrNull('/v1/x')).rejects.toBeInstanceOf(APIError);
  });
});

describe('getJson', () => {
  it("reads the path from the API, uncached, with the caller's signal", async () => {
    vi.mocked(fetchWithAuth).mockResolvedValue(jsonResponse({ teams: [] }));
    const controller = new AbortController();

    await expect(getJson('/admin/agent/teams', controller.signal)).resolves.toEqual({ teams: [] });

    expect(fetchWithAuth).toHaveBeenCalledOnce();
    const [path, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect(path).toBe('/admin/agent/teams');
    expect(init).toStrictEqual({ signal: controller.signal, cache: 'no-store' });
  });

  it("raises the API's error for a refusal", async () => {
    vi.mocked(fetchWithAuth).mockResolvedValue(
      refusal({ type: 'team_not_found', message: 'No such team.' }, 404),
    );

    const error = await rejection(getJson('/admin/agent/teams/ateam_1'));

    expect(error).toMatchObject({
      code: 'team_not_found',
      message: 'No such team.',
      statusCode: 404,
    });
  });
});

describe('jsonRequest', () => {
  it('sends the body as JSON and names no signal unless given one', () => {
    expect(jsonRequest('PATCH', { name: 'Core', expected_revision: 2 })).toStrictEqual({
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: '{"name":"Core","expected_revision":2}',
    });
  });

  it("carries the caller's signal", () => {
    const controller = new AbortController();

    expect(jsonRequest('DELETE', { expected_version: 7 }, controller.signal)).toStrictEqual({
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: '{"expected_version":7}',
      signal: controller.signal,
    });
  });
});

describe('expectOk', () => {
  it('accepts a successful answer without reading its body', async () => {
    const empty = new Response(null, { status: 204 });
    const written = jsonResponse({ ignored: true });

    await expect(expectOk(empty)).resolves.toBeUndefined();
    await expect(expectOk(written)).resolves.toBeUndefined();
    expect(written.bodyUsed).toBe(false);
  });

  it("raises the API's error for a refusal", async () => {
    const error = await rejection(
      expectOk(refusal({ type: 'revision_conflict', message: 'Changed elsewhere.' })),
    );

    expect(error).toMatchObject({
      code: 'revision_conflict',
      message: 'Changed elsewhere.',
      statusCode: 409,
    });
  });

  it('classifies a refusal that is not JSON by its status', async () => {
    const error = await rejection(
      expectOk(
        new Response('<html>Bad Gateway</html>', { status: 502, statusText: 'Bad Gateway' }),
      ),
    );

    expect(error).toMatchObject({ message: 'HTTP 502: Bad Gateway', statusCode: 502 });
  });
});

describe('jsonOrThrowKeeping', () => {
  const keepSetting = (body: { detail?: { error?: { setting?: unknown } } }) => {
    const setting = body?.detail?.error?.setting;
    return typeof setting === 'string' ? { setting } : undefined;
  };

  it('returns the body of a successful answer without picking from it', async () => {
    const pick = vi.fn(keepSetting);

    await expect(jsonOrThrowKeeping(jsonResponse({ revision: 4 }), pick)).resolves.toEqual({
      revision: 4,
    });
    expect(pick).not.toHaveBeenCalled();
  });

  it('adds what the pick keeps to the error the shared parser raises', async () => {
    const resp = refusal(
      { type: 'invalid_setting', message: 'Not a number.', setting: 'max_turns' },
      422,
    );

    const error = await rejection(jsonOrThrowKeeping(resp, keepSetting));

    expect(error).toMatchObject({
      code: 'invalid_setting',
      message: 'Not a number.',
      statusCode: 422,
    });
    expect(error.details).toEqual({ setting: 'max_turns' });
  });

  it('gives the pick the whole body, whichever shape carries the error', async () => {
    const pick = vi.fn((body: { error?: { models?: unknown } }) =>
      Array.isArray(body?.error?.models) ? { models: body.error.models } : undefined,
    );
    const resp = jsonResponse(
      { error: { type: 'verification_failed', message: 'Refused.', models: [{ id: 'm' }] } },
      422,
    );

    const error = await rejection(jsonOrThrowKeeping(resp, pick));

    expect(pick).toHaveBeenCalledWith({
      error: { type: 'verification_failed', message: 'Refused.', models: [{ id: 'm' }] },
    });
    expect(error.code).toBe('verification_failed');
    expect(error.details).toEqual({ models: [{ id: 'm' }] });
  });

  it('leaves the error as it was when the pick keeps nothing', async () => {
    const error = await rejection(
      jsonOrThrowKeeping(refusal({ type: 'invalid_setting', message: 'No key.' }), keepSetting),
    );

    expect(error).toMatchObject({ code: 'invalid_setting', message: 'No key.' });
    expect(error.details).toBeUndefined();
  });

  it('sets details even when the pick keeps an empty set of fields', async () => {
    const error = await rejection(
      jsonOrThrowKeeping(refusal({ type: 'conflict', message: 'Taken.' }), () => ({})),
    );

    expect(error.details).toEqual({});
  });

  it('classifies a refusal that is not JSON by its status and never picks', async () => {
    const pick = vi.fn(keepSetting);
    const resp = new Response('Service Unavailable', { status: 503 });

    const error = await rejection(jsonOrThrowKeeping(resp, pick));

    expect(error).toMatchObject({ message: 'HTTP 503', statusCode: 503 });
    expect(pick).not.toHaveBeenCalled();
  });
});
