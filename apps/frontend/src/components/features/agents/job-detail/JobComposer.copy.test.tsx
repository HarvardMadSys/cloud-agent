import { beforeAll, describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import { RUNNING_JOB } from '@/test/agentJobs';

import { toDisplayJob } from '../adapt/jobAdapter';
import { runtimeNote } from './JobComposer';

// The follow-up composer's standing words: the note on what the next message
// runs with names the agent as people know it, and the box asks for a message
// for the agent while a run is in progress as well as after it.

const english: Translator = (key, vars) => translate('en', key, vars);
const chinese: Translator = (key, vars) => translate('zh-CN', key, vars);

function turn(overrides: Partial<AgentJobApi> = {}) {
  return toDisplayJob({ ...RUNNING_JOB, state: 'succeeded', ...overrides }, {});
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

describe('runtimeNote', () => {
  it('names the agent, never its id, in each of its three notes', () => {
    const codex = turn({ runtime: 'codex' });
    const stopped = turn({ runtime: 'codex', state: 'cancelled', sandbox_id: 'asbx_1' });

    expect(runtimeNote(codex, false, english)).toBe('Continues with Codex');
    expect(runtimeNote(codex, true, english)).toBe('Start a new task · Codex');
    expect(runtimeNote(stopped, false, english)).toBe('Restores any saved changes · Codex');

    expect(runtimeNote(turn(), false, chinese)).toBe('继续使用 Claude Code');
    expect(runtimeNote(codex, true, chinese)).toBe('请开始新任务 · Codex');
    expect(runtimeNote(stopped, false, chinese)).toBe('恢复所有已保存的更改 · Codex');
  });

  it('keeps an agent id it has no name for', () => {
    expect(runtimeNote(turn({ runtime: 'new-agent' }), false, english)).toBe(
      'Continues with new-agent',
    );
  });
});

describe('the follow-up box and Steer now', () => {
  it('ask for a message for the agent, keeping the commands hint', () => {
    expect(english('composer.followUpPlaceholder')).toBe(
      'Add a message for the agent, / for commands',
    );
    expect(chinese('composer.followUpPlaceholder')).toBe('给 Agent 添加消息；/ 输入命令');
  });

  it('say that steering reaches the agent before its next tool call', () => {
    expect(english('composer.steerHint', { keys: 'Ctrl + Enter' })).toBe(
      'Redirect the agent now: it reads this before its next tool call — Ctrl + Enter',
    );
    expect(chinese('composer.steerHint', { keys: 'Ctrl + Enter' })).toBe(
      '立即引导 Agent：它会在下一次调用工具前读到这条消息 — Ctrl + Enter',
    );
  });
});
