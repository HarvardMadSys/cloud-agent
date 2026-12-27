// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import * as edits from '@/lib/api/modelConnectionEdits';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
import { expectReady, held, press } from '@/test/heldRequest';
import { connectionList, modelConnection } from '@/test/modelConnections';

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
}));
vi.mock('@/lib/api/modelConnectionEdits', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnectionEdits')>()),
  recheckConnectionModel: vi.fn(),
}));

const RATE_LIMITED = {
  status: 'failed',
  category: 'rate_limited',
  message: '',
  http_status: 429,
} as const;
const SUPPORTED = {
  status: 'supported',
  category: 'supported',
  message: '',
  http_status: null,
} as const;

/** The agents a model whose OpenAI APIs were rate limited cannot use, with the APIs they needed. */
const UNAVAILABLE: Record<string, api.ModelProtocol[]> = {
  codex: ['responses', 'chat_completions'],
  kilo: ['chat_completions'],
  opencode: ['chat_completions'],
  pi: ['chat_completions'],
};

function status(model: string, runtimes: string[]): api.ModelStatus {
  const limited = runtimes.length < 5;
  return {
    model,
    status: 'ready',
    category: null,
    message: '',
    runtimes,
    paths: [],
    protocols: {
      chat_completions: limited ? RATE_LIMITED : SUPPORTED,
      responses: limited ? RATE_LIMITED : SUPPORTED,
      anthropic_messages: SUPPORTED,
    },
    unavailable: limited ? UNAVAILABLE : {},
    checked_at: '2026-12-21T04:24:00Z',
    efforts: {},
    efforts_checked_at: null,
    agent_efforts: {},
  };
}

const ALL = ['claude-code', 'codex', 'kilo', 'opencode', 'pi'];

const saved = modelConnection({
  models: ['glm-5.4', 'qwen3.6-35b'],
  model_status: [status('glm-5.4', ['claude-code']), status('qwen3.6-35b', ALL)],
  updated_at: '2026-12-21T04:24:30Z',
});

function show(...connections: api.ModelConnection[]) {
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList(connections));
  render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
}

const card = () => screen.getByRole('article', { name: saved.name });

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
});
afterEach(cleanup);

describe('Re-check', () => {
  it('is offered only on a model some agent cannot use', async () => {
    show(saved);
    await screen.findByRole('article', { name: saved.name });

    const row = within(card()).getByText('glm-5.4').closest('li')!;
    expect(row).toHaveTextContent('Claude Code only');
    expect(within(row).getByText('Codex').nextElementSibling).toHaveTextContent(
      /^Responses check: .+ Chat Completions check: .+$/,
    );
    expectReady(within(card()).getByRole('button', { name: 'Re-check glm-5.4' }));
    fireEvent.click(within(card()).getByRole('button', { name: 'Details for qwen3.6-35b' }));
    expect(within(card()).queryByRole('button', { name: 'Re-check qwen3.6-35b' })).toBeNull();
  });

  it('is offered where an agent runs through the helper only because a check failed', async () => {
    // Chat Completions worked; Responses and Anthropic Messages were rate
    // limited, so Codex and Claude Code reach the model translated.
    const translated: api.ModelStatus = {
      ...status('glm-5.3-flash', ALL),
      protocols: {
        chat_completions: SUPPORTED,
        responses: RATE_LIMITED,
        anthropic_messages: RATE_LIMITED,
      },
    };
    show({ ...saved, models: ['glm-5.3-flash'], model_status: [translated] });
    await screen.findByRole('article', { name: saved.name });

    const row = within(card()).getByText('glm-5.3-flash').closest('li')!;
    expect(row).toHaveTextContent('All agents');
    fireEvent.click(within(card()).getByRole('button', { name: 'Details for glm-5.3-flash' }));

    expectReady(within(card()).getByRole('button', { name: 'Re-check glm-5.3-flash' }));
  });

  it('is not offered on a disabled connection', async () => {
    show({ ...saved, enabled: false });
    await screen.findByRole('article', { name: saved.name });

    expect(within(card()).queryByRole('button', { name: /^Re-check/ })).toBeNull();
  });

  it('runs that model’s checks again and draws the row from the answer', async () => {
    const answer = held<api.ModelConnection>();
    vi.mocked(edits.recheckConnectionModel).mockReturnValue(answer.promise);
    show(saved);
    fireEvent.click(await screen.findByRole('button', { name: 'Re-check glm-5.4' }));

    expect(edits.recheckConnectionModel).toHaveBeenCalledWith(saved.id, 'glm-5.4');
    const waiting = within(card()).getByRole('button', { name: 'Re-checking glm-5.4…' });
    expect(waiting).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(waiting);
    expect(edits.recheckConnectionModel).toHaveBeenCalledTimes(1);

    await answer.answer({
      ...saved,
      model_status: [status('glm-5.4', ALL), status('qwen3.6-35b', ALL)],
      updated_at: 'rechecked',
    });

    expect(within(card()).getAllByText('All agents')).toHaveLength(2);
    expect(within(card()).queryByText('Claude Code only')).toBeNull();
    expect(within(card()).queryByRole('button', { name: /^Re-check/ })).toBeNull();
    expect(within(card()).getByRole('status')).toHaveTextContent(
      'Checked again. A check that still could not finish kept what it found before.',
    );
  });

  it('gives focus to the model’s row once its Re-check is gone', async () => {
    vi.mocked(edits.recheckConnectionModel).mockResolvedValue({
      ...saved,
      model_status: [status('glm-5.4', ALL), status('qwen3.6-35b', ALL)],
      updated_at: 'rechecked',
    });
    show(saved);
    const button = await screen.findByRole('button', { name: 'Re-check glm-5.4' });
    press(button);

    await waitFor(() =>
      expect(within(card()).queryByRole('button', { name: /^Re-check/ })).toBeNull(),
    );
    const row = within(card()).getByText('glm-5.4').closest('li');
    await waitFor(() => expect(row).toHaveFocus());
    expect(row).toHaveAttribute('tabindex', '-1');
    expect(within(card()).getByRole('button', { name: 'Edit' })).not.toHaveFocus();
  });

  it('keeps focus on Re-check while the model still needs one', async () => {
    vi.mocked(edits.recheckConnectionModel).mockResolvedValue({
      ...saved,
      updated_at: 'rechecked',
    });
    show(saved);
    const button = await screen.findByRole('button', { name: 'Re-check glm-5.4' });
    press(button);

    expect(await within(card()).findByRole('status')).toHaveTextContent('Checked again.');
    expect(within(card()).getByRole('button', { name: 'Re-check glm-5.4' })).toBe(button);
    expect(button).toHaveFocus();
  });

  it.each([
    [
      new APIError(api.VERIFICATION_FAILED, 'refused', 422),
      'The new check found no agent that can use this model, so nothing was changed. Edit the connection to fix it.',
    ],
    [
      new APIError(api.CHECK_LIMIT, 'limited', 429),
      'Too many checks in the last hour. Nothing was changed; try again later.',
    ],
    [
      new APIError(api.CONNECTION_CHANGED, 'changed', 409),
      'The connection changed while the model was being checked. Nothing was changed; try again.',
    ],
    [
      new APIError(api.VERIFICATION_TIMEOUT, 'timeout', 504),
      'Could not check the model again. Nothing was changed; try again later.',
    ],
  ])('says what a refused re-check changed: nothing', async (cause, message) => {
    vi.mocked(edits.recheckConnectionModel).mockRejectedValue(cause);
    show(saved);
    fireEvent.click(await screen.findByRole('button', { name: 'Re-check glm-5.4' }));

    await waitFor(() => expect(within(card()).getByRole('alert')).toHaveTextContent(message));
    expect(within(card()).getByRole('button', { name: 'Re-check glm-5.4' })).toHaveAttribute(
      'aria-disabled',
      'false',
    );
  });

  it('says in Chinese that the connection changed meanwhile', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.mocked(edits.recheckConnectionModel).mockRejectedValue(
      new APIError(api.CONNECTION_CHANGED, 'changed', 409),
    );
    show(saved);
    fireEvent.click(await screen.findByRole('button', { name: '重新检查 glm-5.4' }));

    await waitFor(() =>
      expect(
        within(screen.getByRole('article', { name: saved.name })).getByRole('alert'),
      ).toHaveTextContent('检查此模型期间连接已被修改，未做任何更改，请重试。'),
    );
  });
});
