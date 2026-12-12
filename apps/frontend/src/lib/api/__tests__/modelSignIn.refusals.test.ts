import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { failure, loadDictionary, say, translate } from '@/lib/i18n/translate';
import * as client from '../client';
import { createModelAccount, finishModelSignIn, startModelSignIn } from '../modelConnections';

// The service's refusals of a sign-in at the model provider, as the Models
// page and the callback page say them (`failure()`): in the reader's language
// where the code has one sentence, in the service's words where the sentence
// names the provider or a connection.

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

afterEach(() => vi.restoreAllMocks());

const REQUESTS = {
  start: startModelSignIn,
  finish: () => finishModelSignIn('one-time-code', 'signed-state'),
  account: createModelAccount,
};

/** What a page says for `request`, refused with `status`, `type` and `message`. */
async function refusal(
  request: keyof typeof REQUESTS,
  status: number,
  type: string,
  message: string,
) {
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    Response.json({ detail: { error: { type, message } } }, { status }),
  );
  const cause = await REQUESTS[request]().catch((caught: unknown) => caught);
  const said = failure(cause, 'modelSignIn.startFailed');
  return {
    en: say((key, vars) => translate('en', key, vars), said),
    zh: say((key, vars) => translate('zh-CN', key, vars), said),
  };
}

const EXPIRED = 'This sign-in expired or was already used. Start again from the Models page.';
const SETTING_UP = 'Your models are already being set up. Refresh the page in a minute.';
const TOO_MANY =
  'You started signing in too many times in the last hour. Try again later, or add the connection by hand.';
const DISABLED = 'This deployment has not turned on model connections.';

describe('a refused model sign-in', () => {
  it.each([
    [
      'start',
      429,
      'model_sign_in_rate_limited',
      TOO_MANY,
      '过去一小时内你发起登录的次数过多。请稍后再试，或手动添加连接。',
    ],
    ['start', 403, 'model_connections_disabled', DISABLED, '此部署尚未开启模型连接功能。'],
    [
      'finish',
      400,
      'model_sign_in_expired',
      EXPIRED,
      '此次登录已过期或已被使用。请回到模型页面重新开始。',
    ],
    ['finish', 403, 'model_connections_disabled', DISABLED, '此部署尚未开启模型连接功能。'],
    [
      'account',
      409,
      'model_sign_in_in_progress',
      SETTING_UP,
      '你的模型正在设置中。请一分钟后刷新页面。',
    ],
    ['account', 403, 'model_connections_disabled', DISABLED, '此部署尚未开启模型连接功能。'],
  ] as const)(
    '%s says a %i %s in the reader’s language',
    async (request, status, type, message, zh) => {
      await expect(refusal(request, status, type, message)).resolves.toEqual({ en: message, zh });
    },
  );

  it('keeps the service’s words where they name the provider', async () => {
    const message =
      'Example Inference did not accept this sign-in, so no key was issued. Start again.';
    await expect(refusal('finish', 400, 'model_sign_in_refused', message)).resolves.toEqual({
      en: message,
      zh: message,
    });
  });
});
