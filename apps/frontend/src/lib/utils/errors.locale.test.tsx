// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { LocaleProvider, useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY, type Locale } from '@/lib/i18n/locales';
import { failure, loadDictionary, say, translate } from '@/lib/i18n/translate';
import { APIError, ERROR_MESSAGES, failureText, getErrorMessage, ownWords, worded } from './errors';

// The words the client says for a failed request itself, and for a refusal it
// words itself, are in the language on screen, wherever a page shows them.

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

function Shown() {
  return <p>{useLocale().locale}</p>;
}

/** A page in `locale`, once that language is on screen. */
async function page(locale: Locale) {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  const view = render(
    <LocaleProvider>
      <Shown />
    </LocaleProvider>,
  );
  await screen.findByText(locale);
  return view;
}

const CLIENT_WORDED: Array<[string, number | undefined, string, string]> = [
  [
    'RATE_LIMIT_EXCEEDED',
    429,
    'Too many requests. Please try again later',
    '请求过于频繁，请稍后再试。',
  ],
  ['TIMEOUT_ERROR', 504, 'Request timeout. Please try again', '请求超时，请重试。'],
  [
    'SERVICE_UNAVAILABLE',
    502,
    'Service temporarily unavailable. Please try again shortly',
    '服务暂时不可用，请稍后再试。',
  ],
  ['SERVER_ERROR', 500, 'Server error. Please try again in a moment', '服务器出错，请稍后再试。'],
  [
    'NETWORK_ERROR',
    undefined,
    'Network error. Please check your connection.',
    '网络错误，请检查网络连接。',
  ],
];

describe("the client's own words for a failed request", () => {
  it.each(CLIENT_WORDED)('say %s in the language on screen', async (code, status, english, zh) => {
    const cause = new APIError(code, status ? `HTTP ${status}: ` : 'Failed to fetch', status);
    expect(getErrorMessage(cause)).toBe(english);

    await page('zh-CN');
    expect(getErrorMessage(cause)).toBe(zh);
    expect(ERROR_MESSAGES[code]).toBe(zh);
  });

  it('keep their English on an English page', async () => {
    await page('en');
    for (const [code, status, english] of CLIENT_WORDED) {
      expect(getErrorMessage(new APIError(code, 'HTTP', status))).toBe(english);
    }
    expect(getErrorMessage('offline')).toBe('An unknown error occurred. Please try again');
  });

  it('say a failure with no words in the language on screen, as ERROR_MESSAGES does', async () => {
    await page('zh-CN');
    for (const silent of ['offline', new APIError('UNKNOWN_ERROR', '', 500), new Error('')]) {
      expect(getErrorMessage(silent)).toBe('发生未知错误，请重试。');
      // A page that compares a message with this entry compares like with like.
      expect(getErrorMessage(silent)).toBe(ERROR_MESSAGES.UNKNOWN_ERROR);
    }
  });

  it("say that a request got no answer in the language on screen, and keep the service's words", async () => {
    await page('zh-CN');
    const unanswered = new APIError('NETWORK_ERROR', 'Failed to fetch');
    expect(failureText(unanswered, 'Could not add it.')).toBe('网络错误，请检查网络连接。');
    expect(failureText(new Error('Repository already exists'), 'Could not add it.')).toBe(
      'Repository already exists',
    );
    expect(
      getErrorMessage(new APIError('revision_conflict', 'Someone changed it first', 409)),
    ).toBe('Someone changed it first');
  });

  it('are English again once the provider is gone', async () => {
    const view = await page('zh-CN');
    view.unmount();
    expect(getErrorMessage(new APIError('SERVER_ERROR', 'HTTP 500', 500))).toBe(
      'Server error. Please try again in a moment',
    );
  });
});

describe('a refusal the client words itself', () => {
  const refusals = { rewrite_limit: 'rewrite.refused.limit' } as const;
  const service = 'Too many prompt improvements in the last hour. Try again later.';

  /** `cause` as a call that knows its endpoint's codes rethrows it. */
  function rethrown(cause: unknown): unknown {
    try {
      worded(refusals)(cause);
    } catch (thrown) {
      return thrown;
    }
    throw new Error('worded() did not throw');
  }

  it('is said in the language on screen, and said again in a new one', async () => {
    const refused = rethrown(new APIError('rewrite_limit', service, 429));
    const message = failure(refused, 'rewrite.error');
    expect(message).toEqual({ key: 'rewrite.refused.limit' });
    expect(say((key) => translate('en', key), message)).toBe(service);
    expect(say((key) => translate('zh-CN', key), message)).toBe(
      '过去一小时内改进提示词的次数过多，请稍后再试。',
    );

    await page('zh-CN');
    expect(getErrorMessage(refused)).toBe('过去一小时内改进提示词的次数过多，请稍后再试。');
    expect(ownWords(refused)).toBe('过去一小时内改进提示词的次数过多，请稍后再试。');
    expect(failureText(refused, 'Could not rewrite.')).toBe(
      '过去一小时内改进提示词的次数过多，请稍后再试。',
    );
  });

  it("keeps the service's words for a code the call's table does not name", () => {
    for (const code of ['rewrite_provider_failed', '__proto__', 'toString']) {
      const refused = rethrown(new APIError(code, 'The provider refused the API key.', 502));
      expect(failure(refused, 'rewrite.error')).toEqual({
        text: 'The provider refused the API key.',
      });
    }
  });

  it('is thrown on as it came', () => {
    const cause = new APIError('rewrite_limit', service, 429);
    expect(rethrown(cause)).toBe(cause);
    const plain = new Error(service);
    expect(rethrown(plain)).toBe(plain);
    expect(failure(plain, 'rewrite.error')).toEqual({ text: service });
  });
});
