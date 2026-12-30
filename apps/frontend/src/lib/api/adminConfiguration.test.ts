import { afterEach, expect, it, vi } from 'vitest';

import {
  changedMeanwhile,
  getConfiguration,
  saveApplicationSetting,
  saveConfiguration,
} from './adminConfiguration';
import * as client from './client';

afterEach(() => vi.restoreAllMocks());

const answer = (status: number, body: object) =>
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  );
const refusal = (type: string, message: string, settings: object[]) => ({
  detail: { error: { type, message, settings } },
});

it('saves one setting at the revision that was read', async () => {
  const fetch = answer(200, { documents: [] });
  await saveApplicationSetting('web_base_url', 'https://agent.example.edu', 7);
  expect(fetch).toHaveBeenCalledExactlyOnceWith(
    '/admin/agent/configuration',
    expect.objectContaining({ method: 'PUT' }),
  );
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({
    documents: [
      {
        document: 'application',
        reviewed_revision: 7,
        changes: { web_base_url: 'https://agent.example.edu' },
      },
    ],
  });
});

it('says what is wrong with the setting, not how many the save refused', async () => {
  const message =
    'Invalid value for Web address (web_base_url). Use an http:// or https:// address.';
  answer(
    422,
    refusal('settings_refused', 'One setting needs a change.', [
      { document: 'application', key: 'web_base_url', message },
    ]),
  );
  await expect(saveApplicationSetting('web_base_url', 'here', 7)).rejects.toMatchObject({
    code: 'settings_refused',
    message,
    statusCode: 422,
  });
});

it('tells what somebody else has saved for the setting meanwhile', async () => {
  const theirs = {
    document: 'application',
    key: 'web_base_url',
    value: 'https://lab.example.edu',
    revision: 9,
    by: 'Ben Holt',
  };
  answer(409, refusal('configuration_changed', 'Someone changed a setting.', [theirs]));
  const cause = await saveApplicationSetting('web_base_url', 'https://a.example.edu', 7).catch(
    (failure: unknown) => failure,
  );
  expect(changedMeanwhile(cause, 'web_base_url')).toEqual(theirs);
  expect(changedMeanwhile(cause, 'public_api_url')).toBeUndefined();
  expect(changedMeanwhile(new Error('No answer.'), 'web_base_url')).toBeUndefined();
});

it('uses recovery access without cookies, session redirects, caches, or credentials in the URL', async () => {
  const normal = vi.spyOn(client, 'fetchWithAuth');
  const recover = vi
    .spyOn(client, 'safeFetch')
    .mockImplementation(async () => new Response('{"pages":[],"documents":{}}'));
  const token = 'test-administrator-recovery-token';
  const change = {
    documents: [
      {
        document: 'application' as const,
        reviewed_revision: 1,
        changes: { gateway_issuer: 'https://identity.example', site_name: null, limit: 1.5 },
      },
    ],
  };
  await getConfiguration(undefined, token);
  await saveConfiguration(change, token);
  expect(normal).not.toHaveBeenCalled();
  expect(recover).toHaveBeenCalledTimes(2);
  for (const [url, init] of recover.mock.calls) {
    expect(url).not.toContain(token);
    expect(init).toMatchObject({
      credentials: 'omit',
      cache: 'no-store',
      headers: { Authorization: `Bearer ${token}` },
    });
  }
  expect(recover.mock.calls[1][1]?.body).toBe(JSON.stringify(change));
});
