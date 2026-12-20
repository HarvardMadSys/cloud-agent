import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { failure, loadDictionary, say, translate } from '@/lib/i18n/translate';
import * as client from '../client';
import { rewritePrompt } from '../promptRewrite';

// The service's refusals of a rewrite, as a page that keeps a `Message` says
// them (`failure()`): in the reader's language where the code has one sentence,
// in the service's words where only the sentence says what happened.

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

afterEach(() => vi.restoreAllMocks());

/** What the composer would say for a rewrite the service refuses with `type` and `message`. */
async function refusal(status: number, type: string, message: string) {
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    Response.json({ detail: { error: { type, message } } }, { status }),
  );
  const cause = await rewritePrompt({
    prompt: 'Add export',
    model: 'selected-model',
    model_connection_id: 'mconn_0123456789abcdef0123456789abcdef',
    clarify: false,
  }).catch((caught: unknown) => caught);
  const said = failure(cause, 'rewrite.error');
  return {
    en: say((key, vars) => translate('en', key, vars), said),
    zh: say((key, vars) => translate('zh-CN', key, vars), said),
  };
}

describe('a refused rewrite', () => {
  it.each([
    [
      409,
      'rewrite_in_progress',
      'Another prompt of yours is still being improved. Wait for it or cancel it.',
      '你还有一份提示词正在改进，请等它完成或将其取消。',
    ],
    [
      429,
      'rewrite_limit',
      'Too many prompt improvements in the last hour. Try again later.',
      '过去一小时内改进提示词的次数过多，请稍后再试。',
    ],
    [
      429,
      'rewrite_rate_limited',
      "The model's quota or request limit was reached. Please try again later.",
      '模型的额度或请求次数已达上限，请稍后再试。',
    ],
    [
      503,
      'rewrite_unavailable',
      'Improve prompt is temporarily unavailable. Please try again.',
      '暂时无法改进提示词，请重试。',
    ],
    [
      409,
      'model_not_available',
      'The selected model cannot be used to improve prompts. Choose another model.',
      '所选模型无法用于改进提示词，请选择其他模型。',
    ],
    [
      503,
      'model_starting',
      'The selected model is starting up. Please try again shortly.',
      '所选模型正在启动，请稍后再试。',
    ],
    [
      502,
      'invalid_rewrite',
      'The model did not return a complete improved prompt. Please try again.',
      '模型没有返回完整的改进结果，请重试。',
    ],
    [
      422,
      'invalid_rewrite_request',
      'Check the draft, the model and the answers.',
      '请检查草稿、模型和回答。',
    ],
  ])('says a %i %s in the reader’s language', async (status, type, message, zh) => {
    await expect(refusal(status, type, message)).resolves.toEqual({ en: message, zh });
  });

  it('keeps the service’s words where only they say what the provider did', async () => {
    const message = 'The provider refused the API key (401/403).';
    await expect(refusal(502, 'rewrite_provider_failed', message)).resolves.toEqual({
      en: message,
      zh: message,
    });
  });
});
