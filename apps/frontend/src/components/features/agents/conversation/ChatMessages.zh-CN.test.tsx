// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import type { AgentEvent } from '../types';
import { EventRow, HistoryTurn } from './ChatMessages';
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
  });
});
