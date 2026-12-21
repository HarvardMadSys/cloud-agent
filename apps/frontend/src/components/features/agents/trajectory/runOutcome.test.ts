import { describe, expect, it } from 'vitest';

import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import { outcomeDetail, runOutcomeOf, toolErrorCount } from './runOutcome';

describe('toolErrorCount', () => {
  it("reads the host's count, in both plurals and the older form", () => {
    expect(toolErrorCount('1 tool call failed')).toBe(1);
    expect(toolErrorCount('3 tool calls failed')).toBe(3);
    expect(toolErrorCount('2 tool call(s) failed')).toBe(2);
  });

  it('reads no count in any other error', () => {
    for (const text of [
      'boom',
      'agent reported an error: 2 tool calls failed',
      '2 tool calls failed.',
      'tool calls failed',
      '',
    ]) {
      expect(toolErrorCount(text)).toBeNull();
    }
  });
});

describe('runOutcomeOf', () => {
  it("reads how a turn ended from its row's state", () => {
    expect(runOutcomeOf({ state: 'succeeded' })).toBe('completed');
    expect(runOutcomeOf({ state: 'failed' })).toBe('failed');
    expect(runOutcomeOf({ state: 'cancelled' })).toBe('cancelled');
    expect(runOutcomeOf({ state: 'cancelled', cancel_requested: true })).toBe('stopped');
  });

  it('keeps how a run ended when a stop was asked for too late', () => {
    expect(runOutcomeOf({ state: 'succeeded', cancel_requested: true })).toBe('completed');
    expect(runOutcomeOf({ state: 'failed', cancel_requested: true })).toBe('failed');
  });

  it('reads no outcome while a turn has not ended, or from a state it does not know', () => {
    for (const state of ['queued', 'running', 'toString', '__proto__', '']) {
      expect(runOutcomeOf({ state })).toBeNull();
    }
  });
});

describe('outcomeDetail', () => {
  const en: Translator = (key, vars) => translate('en', key, vars);

  it('counts the errors a completed run recovered from', () => {
    expect(outcomeDetail(en, { outcome: 'completed', toolErrors: 1 })).toBe(
      '1 recovered tool error',
    );
    expect(outcomeDetail(en, { outcome: 'completed', toolErrors: 2 })).toBe(
      '2 recovered tool errors',
    );
  });

  it('counts the failed calls of any other run, and of one whose end is not known', () => {
    for (const outcome of ['failed', 'stopped', 'cancelled', null] as const) {
      expect(outcomeDetail(en, { outcome, toolErrors: 1 })).toBe('1 tool call failed');
      expect(outcomeDetail(en, { outcome, toolErrors: 3 })).toBe('3 tool calls failed');
    }
  });

  it('says the count in Chinese', async () => {
    await loadDictionary('zh-CN');
    const zh: Translator = (key, vars) => translate('zh-CN', key, vars);
    expect(outcomeDetail(zh, { outcome: 'completed', toolErrors: 2 })).toBe('2 次工具错误，已恢复');
    expect(outcomeDetail(zh, { outcome: 'failed', toolErrors: 2 })).toBe('2 次工具调用失败');
  });
});
