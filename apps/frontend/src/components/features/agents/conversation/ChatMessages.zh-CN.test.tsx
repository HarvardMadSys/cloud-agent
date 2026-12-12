// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import type { AgentEvent } from '../types';
import { EventRow, HistoryTurn } from './ChatMessages';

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
