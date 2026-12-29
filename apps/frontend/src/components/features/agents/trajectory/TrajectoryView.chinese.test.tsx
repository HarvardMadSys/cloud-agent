// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, happened, ownerMessage, text, thinking } from '@/test/trajectories';
import { Harness } from '@/test/trajectoryHarness';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';

// Loaded first: these tests read Chinese synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

const JOBS = [
  jobRow({
    id: 'ajob_1',
    turn_no: 1,
    state: 'succeeded',
    task_prompt: 'Fix the build',
    current_attempt_id: 1,
  }),
];
const show = (attempts: AttemptLog[], jobs?: typeof JOBS) =>
  render(
    <LocaleProvider>
      <Harness attempts={attempts} jobs={jobs} />
    </LocaleProvider>,
  );

/** A build of 15 seconds and the answer. */
const BUILT = attemptLog([
  call('Bash', { command: 'cargo build' }, 'Compiling hybridinference', {
    started_at: '2026-08-19T10:00:00.000Z',
    duration_ms: 15_000,
  }),
  text('the build passes', { started_at: '2026-08-19T10:00:15.000Z', duration_ms: 0 }),
]);

const STEERED = attemptLog([
  call('Bash', 'make', 'built'),
  ownerMessage('Also run the linter'),
  text('The build and the linter pass.'),
]);

describe('TrajectoryView in Chinese', () => {
  it('names the overview, its controls and the step list in Chinese', async () => {
    show([BUILT]);

    const trajectory = await screen.findByRole('region', { name: '轨迹' });
    expect(within(trajectory).getByRole('heading', { name: '执行概览' })).toBeInTheDocument();
    expect(within(trajectory).getByText(/^\d+ 步$/)).toBeInTheDocument();
    expect(screen.getByRole('group', { name: '概览排列方式' })).toHaveTextContent('步骤时间');
    expect(screen.getByRole('group', { name: '只显示' })).toHaveTextContent(
      '错误 0用户 0助手 1工具 1其他 0',
    );
    const answer = screen.getByText('the build passes').closest('button')!;
    expect(within(answer).getByText('助手')).toBeInTheDocument();
    const toolRow = screen.getByText('Compiling hybridinference').closest('button')!;
    expect(within(toolRow).getByText('工具')).toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: '搜索步骤' })).toHaveAttribute(
      'placeholder',
      '搜索步骤',
    );
    expect(screen.getByRole('button', { name: '下载日志' })).toHaveAttribute(
      'title',
      '将此任务的所有存储记录保存为 .ndjson 文件',
    );
    expect(screen.getByRole('region', { name: '时间分布' })).toHaveTextContent('还没有记录时间。');
    expect(screen.getByText('第 1 次运行')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '运行详情 ›' })).toBeInTheDocument();
    expect(within(toolRow).getByText('Bash')).toBeInTheDocument();

    fireEvent.change(screen.getByRole('searchbox', { name: '搜索步骤' }), {
      target: { value: 'nothing like this' },
    });
    expect(screen.getByText('没有与“nothing like this”匹配的步骤。')).toBeInTheDocument();
  });

  it('marks a message sent into the turn in Chinese', async () => {
    show([STEERED], JOBS);

    const row = (await screen.findByText('Also run the linter')).closest('button')!;
    expect(within(row).getByText('用户')).toBeInTheDocument();
    expect(within(row).getByText('引导 · 第 2 步期间')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索步骤' }), {
      target: { value: '引导消息' },
    });
    expect(screen.getByText('1/4')).toBeInTheDocument();
  });

  const NAMED = [
    attemptLog([
      thinking('checking the logs'),
      call('Bash', 'make', 'built', { duration_ms: 15_000 }),
      happened('tool_result', {}, { output: 'stray' }),
      call('', 'unnamed call', null, { name: null, state: 'open' }),
      happened('error', {}, { state: 'failed', output: 'Host failed' }),
      text('the build passes'),
    ]),
  ];

  it('searches the names a reader of Chinese sees, not the English ones', async () => {
    show(NAMED, JOBS);
    const search = await screen.findByRole('searchbox', { name: '搜索步骤' });

    fireEvent.change(search, { target: { value: '助手消息' } });
    expect(screen.getByText('1/7')).toBeInTheDocument();
    expect(screen.getByText('the build passes')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '助手消息（助手，第 7 步）' })).toHaveClass(
      'opacity-80',
    );
    expect(screen.getByRole('button', { name: '思考（助手，第 2 步）' })).toHaveClass('opacity-20');

    fireEvent.change(search, { target: { value: '事件' } });
    expect(screen.getByText('Host failed')).toBeInTheDocument();
    expect(screen.getByText('1/7')).toBeInTheDocument();

    fireEvent.change(search, { target: { value: 'Assistant message' } });
    expect(screen.getByText('没有与“Assistant message”匹配的步骤。')).toBeInTheDocument();
  });
});
