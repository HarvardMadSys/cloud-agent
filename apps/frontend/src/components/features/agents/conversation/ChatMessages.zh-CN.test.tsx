// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import type { AgentEvent } from '../types';
import { EventList, EventRow, HistoryTurn } from './ChatMessages';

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
});

describe("the run's own status in Chinese", () => {
  function renderList(events: AgentEvent[], live = false) {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <EventList
          events={events}
          jobId="ajob_1"
          live={live}
          renderEvent={(event, _index, blockKey) => <EventRow event={event} blockKey={blockKey} />}
        />
      </LocaleProvider>,
    );
  }

  it('says the sandbox is ready, and a retried request, in Chinese', () => {
    renderList([
      { kind: 'lifecycle', text: 'started', sourceEventId: 1 },
      { kind: 'lifecycle', text: 'workspace_ready', sourceEventId: 2 },
      { kind: 'model_retry', attempt: 6, maxRetries: 15, notices: 6, sourceEventId: 3 },
      { kind: 'message', text: 'Done.', sourceEventId: 4 },
    ]);

    expect(screen.getByText('沙箱已就绪')).toBeInTheDocument();
    expect(screen.getByText('模型提供方繁忙。共重试了 6 次。')).toBeInTheDocument();
  });

  it('counts down to the next try in Chinese while it is being retried', () => {
    renderList([{ kind: 'model_retry', attempt: 2, maxRetries: 15, sourceEventId: 1 }], true);

    expect(screen.getByText('模型提供方繁忙。正在重试（第 2/15 次）…')).toBeInTheDocument();
  });

  it('says a cancelled call was cancelled', () => {
    renderList([
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'sleep 600',
        resultState: 'cancelled',
        sourceEventId: 1,
      },
    ]);

    expect(screen.getByText('已取消')).toBeInTheDocument();
  });

  it('says a call the owner stopped was stopped by them, keeping its message for Detailed', () => {
    renderList([
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'npm test',
        output: ['[Request interrupted by user for tool use]'],
        outputIsError: true,
        resultState: 'cancelled',
        stoppedByOwner: true,
        sourceEventId: 1,
      },
    ]);

    expect(screen.getAllByText('已由你停止').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: '展开工具调用' }));
    expect(screen.getByText('调用停止前没有记录到输出。')).toBeInTheDocument();
    expect(screen.queryByText('发送给 Agent 的消息')).not.toBeInTheDocument();
  });
});
