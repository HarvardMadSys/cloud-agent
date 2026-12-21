// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { ModelStatus } from '@/lib/api/modelConnections';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { ModelStatusList } from './ModelStatusList';

// #1684: a model that works with some agents only says why the others cannot
// use it, from the checks its verification stored, in the owner's language.

const checked = (status: string, category: string) => ({
  status,
  category,
  message: 'not shown: the page words each category itself',
  http_status: null,
});

/** A model whose Chat Completions and Responses checks failed: Claude Code alone. */
const claudeCodeOnly: ModelStatus = {
  model: 'limited-model',
  status: 'ready',
  category: null,
  message: '',
  runtimes: ['claude-code'],
  paths: [],
  protocols: {
    chat_completions: checked('unsupported', 'request_rejected'),
    responses: checked('failed', 'rate_limited'),
    anthropic_messages: checked('supported', 'supported'),
  },
  unavailable: {
    codex: ['responses', 'chat_completions'],
    kilo: ['chat_completions'],
    opencode: ['chat_completions'],
    pi: ['chat_completions'],
  },
  checked_at: '2026-12-21T00:00:00Z',
  efforts: {},
  efforts_checked_at: null,
};

function renderList(statuses: ModelStatus[], locale: 'en' | 'zh-CN' = 'en') {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  return render(
    <LocaleProvider>
      <ModelStatusList statuses={statuses} efforts={false} />
    </LocaleProvider>,
  );
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('ModelStatusList', () => {
  it('names, for each group of agents left out, the checks they needed that did not pass', () => {
    renderList([claudeCodeOnly]);

    expect(screen.getByText('Works with Claude Code')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Not with Codex: Responses check: The provider is rate limiting this key (429). ' +
          'Try again later. Chat Completions check: The provider rejected a streaming ' +
          'request with a tool (400/422). The model may not support tool calls.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/^Not with Kilo Code, OpenCode, pi: Chat Completions check: /),
    ).toBeInTheDocument();
    // The provider's own text is never shown, only the category's sentence.
    expect(screen.queryByText(/not shown/)).not.toBeInTheDocument();
  });

  it('says it in the chosen language', async () => {
    renderList([claudeCodeOnly], 'zh-CN');

    expect(
      await screen.findByText(/^不可用于 Codex：Responses 检查：此密钥被服务商限流（429）/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/^不可用于 Kilo Code, OpenCode, pi：Chat Completions 检查：/),
    ).toBeInTheDocument();
  });

  it('adds nothing for a model every agent can use, or one the server says nothing about', () => {
    const everyAgent: ModelStatus = {
      ...claudeCodeOnly,
      model: 'every-agent',
      runtimes: ['claude-code', 'codex', 'kilo', 'opencode', 'pi'],
      unavailable: {},
    };
    const olderServer: ModelStatus = { ...claudeCodeOnly, model: 'older-server' };
    delete olderServer.unavailable;
    renderList([everyAgent, olderServer]);

    expect(screen.queryByText(/^Not with/)).not.toBeInTheDocument();
  });

  it('leaves a model no agent can use to its own line', () => {
    renderList([{ ...claudeCodeOnly, status: 'unsupported', runtimes: [] }]);

    expect(
      screen.getByText('No agent can use this model. Edit the connection to fix it.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Not with/)).not.toBeInTheDocument();
  });
});
