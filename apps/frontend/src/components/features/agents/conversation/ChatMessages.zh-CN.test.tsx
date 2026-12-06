// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import type { AgentEvent } from '../types';
import { EventList, EventRow, HistoryTurn } from './ChatMessages';
import { SubagentLinks } from './SubagentSwitch';
import type { TranscriptPresentation } from './transcriptPresentation';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('a finished turn in Chinese', () => {
  it('offers its execution in Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const onOpenRun = vi.fn();
    render(
      <LocaleProvider>
        <HistoryTurn
          busy={false}
          onOpenRun={onOpenRun}
          turn={{
            key: 'history',
            jobId: 'history',
            displayNo: 1,
            state: 'done',
            messages: [],
            fallbackResponses: [],
            promptCard: 'Check the tests.',
            forkable: true,
            toolCalls: 0,
            prompt: 'Check the tests.',
            lastResponse: 'The change is ready.',
            isCurrent: false,
            events: [],
          }}
        />
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '查看执行过程' }));
    expect(onOpenRun).toHaveBeenCalledWith('history', 1);
  });
});

describe('a recorded task or delegation in Chinese', () => {
  const delegation: AgentEvent = {
    kind: 'tool_use',
    tool: 'Task',
    detail: 'Review',
    input: { description: 'Review', prompt: 'Check the tests.' },
  };

  /** One recorded call, whose subagent the page can switch to. */
  function renderCall(event: AgentEvent, presentation?: TranscriptPresentation) {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const open = vi.fn();
    render(
      <LocaleProvider>
        <SubagentLinks.Provider
          value={() => ({ activity: { description: 'Review', title: 'Delegate task' }, open })}
        >
          <EventRow event={event} jobId="history" presentation={presentation} />
        </SubagentLinks.Provider>
      </LocaleProvider>,
    );
    return open;
  }

  it('names a delegation card and its way to the subagent', () => {
    const open = renderCall(delegation);
    const card = screen.getByRole('region', { name: '子 Agent 活动' });
    expect(within(card).getByText('子 Agent')).toBeInTheDocument();
    const switchTo = within(card).getByRole('button', { name: '切换到子 Agent：Review' });
    expect(switchTo).toHaveTextContent('切换到子 Agent');
    expect(switchTo).toHaveAttribute('title', '切换到此子 Agent');

    fireEvent.click(switchTo);
    expect(open).toHaveBeenCalledTimes(1);
  });

  it('names the way to the subagent from a compact call', () => {
    renderCall(delegation, 'compact');
    expect(screen.getByRole('button', { name: '切换到子 Agent：Review' })).toHaveAttribute(
      'title',
      '切换到此子 Agent',
    );
  });

  it('names a task card', () => {
    renderCall({
      kind: 'tool_use',
      tool: 'update_plan',
      detail: 'Plan',
      input: { plan: [{ step: 'Run the tests', status: 'pending' }] },
    });
    const card = screen.getByRole('region', { name: '任务活动' });
    expect(within(card).getByText('任务')).toBeInTheDocument();
    expect(within(card).getByText('调用详情')).toBeInTheDocument();
  });
});

describe('a recorded call in Chinese', () => {
  /** One ordinary call, as the transcript shows it in its standard presentation. */
  function renderCall(event: Extract<AgentEvent, { kind: 'tool_use' }>) {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <EventRow event={event} jobId="history" presentation="standard" />
      </LocaleProvider>,
    );
  }

  it('says its row, the way to open it and what it recorded in Chinese', () => {
    renderCall({
      kind: 'tool_use',
      tool: 'Bash',
      detail: 'pytest -q',
      input: { command: 'pytest -q' },
      output: [''],
      resultState: 'received',
      parentToolUseId: 'toolu_lead',
    });
    const calls = screen.getByRole('list', { name: '工具调用' });
    expect(within(calls).getByText('子 Agent 工具')).toHaveAttribute('title', '委派自 toolu_lead');

    fireEvent.click(screen.getByRole('button', { name: '展开工具调用' }));
    expect(screen.getByRole('button', { name: '收起工具调用' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByText('Bash · 第 1 次调用')).toBeInTheDocument();
    expect(screen.getByText('工具调用')).toBeInTheDocument();
    expect(screen.getByText('结果')).toBeInTheDocument();
    expect(screen.getByText('没有记录输出文本。')).toBeInTheDocument();
  });

  it('says a call still waits for its result in Chinese', () => {
    renderCall({
      kind: 'tool_use',
      tool: 'Read',
      detail: 'README.md',
      input: { file_path: 'README.md' },
      resultState: 'waiting',
    });

    fireEvent.click(screen.getByRole('button', { name: '展开工具调用' }));
    expect(screen.getByText('正在等待工具结果…')).toBeInTheDocument();
  });
});

describe('subagent calls folded in Chinese', () => {
  /** A call one subagent made that returned normally. */
  const call = (id: number, owner: string): AgentEvent => ({
    kind: 'tool_use',
    tool: 'Read',
    detail: `file ${id}`,
    output: ['ok'],
    resultState: 'received',
    sourceEventId: id,
    parentToolUseId: owner,
  });

  it.each([
    { owners: ['a', 'a'], text: '来自子 Agent 的 2 次工具调用' },
    { owners: ['a', 'b', 'a'], text: '来自 2 个子 Agent 的 3 次工具调用' },
  ])('counts them as $text', ({ owners, text }) => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <EventList
          events={owners.map((owner, index) => call(index + 1, owner))}
          jobId="history"
          renderEvent={() => null}
        />
      </LocaleProvider>,
    );

    const calls = screen.getByRole('list', { name: '工具调用' });
    expect(within(calls).getByRole('listitem')).toHaveTextContent(new RegExp(`^${text}$`));
  });
});
