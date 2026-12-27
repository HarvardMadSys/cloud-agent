// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AgentConfigApi } from '@/lib/api/agents';
import { agentConfig, providedSource, TEST_PROVIDED } from '@/test/connectionConfig';
import { useComposerModel } from './useComposerModel';
import { useStartModel } from './useStartModel';

vi.mock('@/components/providers', () => ({
  useLocale: () => ({ locale: 'en', t: (key: string) => key }),
}));

const PROVIDED = { model: 'model-1', connectionId: TEST_PROVIDED };

/** An owner whose default the server resolved to a provided model. */
function loaded(): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['codex'],
    github_connected: true,
    github_install_url: null,
    default_model: 'model-1',
    default_model_connection_id: TEST_PROVIDED,
    model_connections_enabled: true,
    model_connections: [],
    provided_sources: [providedSource(['model-1', 'model-2'])],
  });
}

function composer(config: AgentConfigApi) {
  const view = renderHook(() =>
    useComposerModel(null, 'codex', 'models', () => {}, useStartModel()),
  );
  act(() => view.result.current.adoptModels(config));
  return view;
}

afterEach(cleanup);

describe('a provided model a new owner starts on', () => {
  it('runs with nothing chosen, and nothing counted down beside it', () => {
    vi.useFakeTimers();
    try {
      const { result } = composer(loaded());
      // No timer is set: there is no day to wait out.
      expect(vi.getTimerCount()).toBe(0);
      expect(result.current.missingModel).toBe(false);
      expect(result.current.choice).toEqual(PROVIDED);
      expect(result.current.requestFields).toEqual({
        model: 'model-1',
        model_connection_id: TEST_PROVIDED,
      });
      expect(result.current.unavailableHint).toBe('');
      expect(result.current.picker).not.toHaveProperty('optionNotes');
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the model previewed before switching task accounts', () => {
  it.each([
    { connection: '', expected: PROVIDED },
    { connection: 'removed-source', expected: null },
  ])(
    'matches the submitted choice for a draft with connection "$connection"',
    ({ connection, expected }) => {
      const draft = { chosenModel: 'old-model', chosenModelConnectionId: connection };
      const view = renderHook(
        (mode: 'models' | 'subscription') =>
          useComposerModel(draft, 'codex', mode, () => {}, useStartModel()),
        { initialProps: 'subscription' as 'models' | 'subscription' },
      );
      act(() => view.result.current.adoptModels(loaded()));
      expect(view.result.current.destination('models', 'codex')).toEqual(expected);
      view.rerender('models');
      expect(view.result.current.missingModel).toBe(expected === null);
      expect(view.result.current.requestFields).toEqual(
        expected
          ? { model: expected.model, model_connection_id: expected.connectionId }
          : { model: '' },
      );
    },
  );
});

describe('the default model of a config that is still to be confirmed', () => {
  /** `loaded()` once the owner's newest turn ran on another model. */
  const newer = { ...loaded(), default_model: 'model-2' };

  function opened() {
    const view = renderHook(() =>
      useComposerModel(null, 'codex', 'models', () => {}, useStartModel()),
    );
    act(() => view.result.current.adoptModels(loaded(), true));
    expect(view.result.current.choice).toEqual(PROVIDED);
    return view;
  }

  it('gives way to the one the server resolves now, once', () => {
    const { result } = opened();
    act(() => result.current.adoptModels(newer));
    expect(result.current.choice.model).toBe('model-2');
    act(() => result.current.adoptModels(loaded()));
    expect(result.current.choice.model).toBe('model-2');
  });

  it('leaves a model the owner chose meanwhile', () => {
    const { result } = opened();
    act(() => result.current.picker.onChange(result.current.picker.value));
    act(() => result.current.adoptModels(newer));
    expect(result.current.choice).toEqual(PROVIDED);
  });
});
