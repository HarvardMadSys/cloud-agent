import { existsSync, readFileSync } from 'node:fs';
import { dirname, relative, resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

// A fresh copy of the module for each test, so each starts with only English.
async function freshTranslate() {
  vi.resetModules();
  return import('./translate');
}

afterEach(() => {
  vi.doUnmock('./dictionaries/zh-CN');
  vi.resetModules();
});

describe('loadDictionary', () => {
  it('has English from the start', async () => {
    const { isDictionaryLoaded, loadDictionary, translate } = await freshTranslate();
    expect(isDictionaryLoaded('en')).toBe(true);
    expect(translate('en', 'settings.title')).toBe('My settings');
    await expect(loadDictionary('en')).resolves.toMatchObject({ 'settings.title': 'My settings' });
  });

  it('answers in English until the Chinese has loaded', async () => {
    const { isDictionaryLoaded, loadDictionary, translate } = await freshTranslate();
    expect(isDictionaryLoaded('zh-CN')).toBe(false);
    expect(translate('zh-CN', 'settings.title')).toBe('My settings');
    expect(translate('zh-CN', 'settings.usage.showMore', { count: 7 })).toBe('Show 7 more');

    await loadDictionary('zh-CN');
    expect(isDictionaryLoaded('zh-CN')).toBe(true);
    expect(translate('zh-CN', 'settings.title')).toBe('我的设置');
    expect(translate('zh-CN', 'settings.usage.showMore', { count: 7 })).toBe('再显示 7 个');
  });

  it('fetches a dictionary once, however many ask for it', async () => {
    const { loadDictionary } = await freshTranslate();
    const first = loadDictionary('zh-CN');
    // Asked again while on its way: the same request, not a second one.
    expect(loadDictionary('zh-CN')).toBe(first);
    const chinese = await first;
    await expect(loadDictionary('zh-CN')).resolves.toBe(chinese);
  });

  it('forgets a failed fetch, so the next request tries again', async () => {
    vi.resetModules();
    vi.doMock('./dictionaries/zh-CN', () => {
      throw new Error('Loading chunk failed: temporary network error');
    });
    const { isDictionaryLoaded, loadDictionary, translate } = await import('./translate');
    const first = loadDictionary('zh-CN');
    expect(loadDictionary('zh-CN')).toBe(first);
    await expect(first).rejects.toThrow();
    expect(isDictionaryLoaded('zh-CN')).toBe(false);
    expect(translate('zh-CN', 'settings.title')).toBe('My settings');

    // The chunk server recovered.
    vi.doUnmock('./dictionaries/zh-CN');
    await expect(loadDictionary('zh-CN')).resolves.toMatchObject({ 'settings.title': '我的设置' });
    expect(translate('zh-CN', 'settings.title')).toBe('我的设置');
  });
});

describe('strings the server sent', () => {
  it('answer until the dictionary itself is in, for their caller alone', async () => {
    const { isDictionaryLoaded, loadDictionary, translate } = await freshTranslate();
    const sent = { 'settings.title': '我的设置' } as const;
    expect(translate('zh-CN', 'settings.title', undefined, sent)).toBe('我的设置');
    // A caller without them, such as another request's page, reads English.
    expect(translate('zh-CN', 'settings.title')).toBe('My settings');
    // A string the server did not send is English until then.
    expect(translate('zh-CN', 'settings.usage.showMore', { count: 7 }, sent)).toBe('Show 7 more');
    // English is untouched, and the language still counts as not loaded.
    expect(translate('en', 'settings.title', undefined, sent)).toBe('My settings');
    expect(isDictionaryLoaded('zh-CN')).toBe(false);

    await loadDictionary('zh-CN');
    expect(translate('zh-CN', 'settings.usage.showMore', { count: 7 }, sent)).toBe('再显示 7 个');
    // Once it is in, the dictionary answers, whatever was sent.
    expect(translate('zh-CN', 'settings.title', undefined, { 'settings.title': 'stale' })).toBe(
      '我的设置',
    );
  });
});

describe('failure', () => {
  it("says an error's own words, and the page's when it has none", async () => {
    const { failure } = await freshTranslate();
    const { APIError } = await import('@/lib/utils/errors');
    expect(failure(new Error('GitHub did not answer.'), 'integrations.loadFailed')).toEqual({
      text: 'GitHub did not answer.',
    });
    // An error body without a message: shown as its text, it would say nothing.
    for (const empty of [new APIError('UNKNOWN_ERROR', '', 500), new Error(' \n')]) {
      expect(failure(empty, 'integrations.disconnectFailed', { name: 'GitHub' })).toEqual({
        key: 'integrations.disconnectFailed',
        vars: { name: 'GitHub' },
      });
    }
    expect(failure('offline', 'gitPanel.loadFailed')).toEqual({ key: 'gitPanel.loadFailed' });
  });

  it("says the page's words for what the client wrote itself", async () => {
    const { failure } = await freshTranslate();
    const { jsonOrThrow, safeFetch } = await import('@/lib/api/client');
    const refused = (resp: Response) => jsonOrThrow(resp).catch((cause: unknown) => cause);
    // An edge's HTML 502 while the service restarts and the service's
    // plain-text 500: "HTTP 502" and "HTTP 500" said nothing of the page's
    // own, and only in English.
    for (const cause of [
      await refused(new Response('<html>bad gateway</html>', { status: 502 })),
      await refused(new Response('Internal Server Error', { status: 500 })),
    ]) {
      expect(failure(cause, 'terminal.loadFailed')).toEqual({ key: 'terminal.loadFailed' });
    }
    // A request that got no answer: "Failed to fetch" was English too, but the
    // reader can act on a lost connection, so it says that in their language.
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    try {
      const unanswered = await safeFetch('/v1/agent/terminals').catch((error: unknown) => error);
      expect(failure(unanswered, 'terminal.loadFailed')).toEqual({ key: 'common.networkError' });
    } finally {
      vi.unstubAllGlobals();
    }
    // What the service said is still shown as it said it.
    const said = await refused(
      new Response(JSON.stringify({ detail: 'The workspace has stopped.' }), { status: 409 }),
    );
    expect(failure(said, 'terminal.loadFailed')).toEqual({ text: 'The workspace has stopped.' });
  });
});

/**
 * Every module `entry` imports for its values, directly or through another.
 * `import type` is erased from the bundle, and a dynamic `import()` is a chunk
 * of its own, so neither is followed.
 */
function bundledWith(entry: string): string[] {
  const seen = new Set<string>();
  const visit = (file: string) => {
    if (seen.has(file)) return;
    if (!existsSync(file)) throw new Error(`Cannot resolve ${file}`);
    seen.add(file);
    const source = readFileSync(file, 'utf8');
    for (const [, typeOnly, specifier] of source.matchAll(
      /^import\s+(type\s+)?[^;]*?\sfrom\s+'([^']+)';/gm,
    )) {
      if (!typeOnly && specifier.startsWith('.')) visit(resolve(dirname(file), `${specifier}.ts`));
    }
  };
  visit(entry);
  return [...seen];
}

describe('the dictionary every page loads', () => {
  it('carries no Chinese', () => {
    const files = bundledWith(resolve(__dirname, 'translate.ts'));
    expect(files.length).toBeGreaterThan(2);
    // A feature's Chinese belongs in its own `<name>.zh-CN.ts`, imported only
    // by `zh-CN.ts`: kept beside the English in one module, it would ship to
    // every reader of English.
    const withChinese = files
      .filter((file) => /\p{Script=Han}/u.test(readFileSync(file, 'utf8')))
      .map((file) => relative(__dirname, file));
    expect(withChinese).toEqual([]);
  });
});
