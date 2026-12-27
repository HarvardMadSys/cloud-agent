import { beforeAll, describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import { RUNNING_JOB } from '@/test/agentJobs';

import { toDisplayJob } from '../adapt/jobAdapter';
import { ownRunNote, runtimeNote } from './JobComposer';

const english: Translator = (key, vars) => translate('en', key, vars);
const chinese: Translator = (key, vars) => translate('zh-CN', key, vars);

function turn(overrides: Partial<AgentJobApi> = {}) {
  return toDisplayJob({ ...RUNNING_JOB, state: 'succeeded', ...overrides }, {});
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

describe('runtimeNote', () => {
  it('names the agent, never its id, in each of its notes', () => {
    const codex = turn({ runtime: 'codex' });
    const stopped = turn({ runtime: 'codex', state: 'cancelled', sandbox_id: 'asbx_1' });

    expect(runtimeNote(codex, english)).toBe('Continues with Codex');
    expect(runtimeNote(stopped, english)).toBe('Restores any saved changes · Codex');

    expect(runtimeNote(turn(), chinese)).toBe('继续使用 Claude Code');
    expect(runtimeNote(stopped, chinese)).toBe('恢复所有已保存的更改 · Codex');
  });

  it('keeps an agent id it has no name for', () => {
    expect(runtimeNote(turn({ runtime: 'new-agent' }), english)).toBe('Continues with new-agent');
  });
});

describe('ownRunNote', () => {
  const running = { model: 'gpt-5', modelConnectionId: null, reasoningEffort: 'high' };
  const same = { choice: { model: 'gpt-5', connectionId: null }, effort: 'high' };
  const skill = (id: number) => ({ id, name: `skill-${id}`, description: '', revision: 1 });

  it('lets a draft join the run that has its model, reasoning level and skills', () => {
    const turn = { ...running, skillIds: [3, 12] };
    expect(ownRunNote(turn, same, [skill(12), skill(3)], english)).toBe('');
    expect(ownRunNote(running, same, [], english)).toBe('');
  });

  it('says why a draft with other skills starts the next run', () => {
    const note =
      'Different skills are selected, so this message starts the next run instead of joining the run in progress.';
    expect(ownRunNote({ ...running, skillIds: [] }, same, [skill(3)], english)).toBe(note);
    expect(ownRunNote({ ...running, skillIds: [3] }, same, [], english)).toBe(note);
    expect(ownRunNote({ ...running, skillIds: [3] }, same, [], chinese)).toBe(
      '已选择其他技能，此消息将开始下一次运行，不会加入正在进行的这次运行。',
    );
  });

  it('names the model first when that differs too', () => {
    const other = { ...same, choice: { model: 'glm-5.1', connectionId: null } };
    expect(ownRunNote({ ...running, skillIds: [] }, other, [skill(3)], english)).toMatch(
      /^A different model is selected/,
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
