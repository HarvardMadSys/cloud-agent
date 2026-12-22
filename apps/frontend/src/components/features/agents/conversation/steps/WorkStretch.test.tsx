// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import type { ToolUseEvent } from '../../types';
import type { LiveStatus } from '../LiveAgentStatus';
import { RowDisclosureProvider } from './rowDisclosure';
import type { ChatRow, StepChatRow, WorkStretchBlock } from './types';
import { WorkStretch, type WorkStretchProps } from './WorkStretch';

vi.mock('./stepReading', () => ({
  readStep: ([call]: ToolUseEvent[]) => ({ title: `Title of ${call.detail}` }),
}));

function call(id: string, resultState: ToolUseEvent['resultState'] = 'received'): ToolUseEvent {
  return { kind: 'tool_use', id, tool: 'Bash', detail: id, resultState } as ToolUseEvent;
}

function step(id: string, resultState?: ToolUseEvent['resultState'], more: string[] = []) {
  const calls = [{ event: call(id, resultState), blockKey: `key:${id}` }];
  return { kind: 'step', key: id, anchors: [`key:${id}`, ...more], calls } as StepChatRow;
}

function stretch(steps: number, failed = 0, rows: ChatRow[] = [step('a')]): WorkStretchBlock {
  return { kind: 'stretch', key: 'a', rows, steps, failed };
}

const THINKING: LiveStatus = {
  said: 'liveStatus.waiting',
  agent: 'Codex',
  startedAt: '2026-10-10T12:00:00Z',
  activity: ['Waiting for LLM response'],
};

function running(id: string): LiveStatus {
  const tool = { call: call(id, 'waiting') };
  return { ...THINKING, said: 'liveStatus.runningTool', tool, activity: ['tool', id] };
}

function draw(props: Partial<WorkStretchProps> & Pick<WorkStretchProps, 'stretch'>) {
  return (
    <WorkStretch completed={false} {...props}>
      {props.children ?? (() => <p>The rows</p>)}
    </WorkStretch>
  );
}

const anchorsIn = (root: Element) =>
  [...root.querySelectorAll('[data-block-key]')].map((one) => one.getAttribute('data-block-key'));

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime('2026-10-10T12:00:58Z');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  Reflect.deleteProperty(HTMLElement.prototype, 'animate');
});

describe('a settled stretch', () => {
  it.each([
    [1, 0, false, '1 step'],
    [15, 0, true, '15 steps'],
    [15, 2, false, '15 steps, 2 failed'],
    [15, 2, true, '15 steps, 2 failed and recovered'],
    [1, 1, true, '1 step, 1 failed and recovered'],
    [0, 0, true, 'Agent notes'],
  ])('says %i steps with %i failed, completed %s', (steps, failed, completed, words) => {
    render(draw({ stretch: stretch(steps, failed), completed }));
    const line = screen.getByRole('button', { name: words });
    expect(line).toHaveAttribute('aria-expanded', 'false');
    expect(line.outerHTML.replace(words, '')).not.toMatch(/red|danger|error/);
    expect(line.querySelector('[data-disclosure-chevron]')).not.toBeNull();
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByRole('timer')).toBeNull();
  });

  it('says it in Chinese', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const view = (block: WorkStretchBlock, status: LiveStatus | null = null) => (
      <LocaleProvider>{draw({ stretch: block, completed: true, status })}</LocaleProvider>
    );
    const { rerender } = render(view(stretch(15, 2)));
    expect(screen.getByRole('button')).toHaveTextContent(/^15 个步骤，2 个失败后已恢复$/);
    rerender(view(stretch(1)));
    expect(screen.getByRole('button')).toHaveTextContent(/^1 个步骤$/);
    rerender(view(stretch(10), THINKING));
    expect(screen.getByRole('button')).toHaveTextContent(/^正在思考…，此前已完成 10 个步骤$/);
  });

  it('draws its rows only while open, on the anchors they carry themselves', () => {
    const rows = [step('a', 'received', ['key:todo']), step('b')];
    const children = vi.fn(() =>
      rows.map((row) => <p key={row.key} data-block-key={row.anchors[0]} />),
    );
    const { container } = render(draw({ stretch: stretch(2, 0, rows), children }));
    expect(children).not.toHaveBeenCalled();
    expect(anchorsIn(container)).toEqual(['key:a', 'key:todo', 'key:b']);

    const line = screen.getByRole('button', { name: '2 steps' });
    fireEvent.click(line);
    expect(line).toHaveAttribute('aria-expanded', 'true');
    const body = document.getElementById(line.getAttribute('aria-controls') ?? '');
    expect(body).toBeVisible();
    expect(body).toHaveClass('ui-enter');
    expect(anchorsIn(container)).toEqual(['key:a', 'key:b']);
    expect(anchorsIn(body as HTMLElement)).toEqual(['key:a', 'key:b']);

    fireEvent.click(line);
    expect(body).not.toBeVisible();
    expect(anchorsIn(container)).toEqual(['key:a', 'key:todo', 'key:b']);
  });

  it('is not a toggle with nothing to open', () => {
    render(draw({ stretch: stretch(0, 0, []) }));
    expect(screen.getByText('Agent notes')).toBeVisible();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('is left as it was by an event that changes nothing in it', () => {
    const drawn = vi.fn();
    const Row = () => {
      drawn();
      return null;
    };
    const props = () => ({ stretch: stretch(2), children: () => <Row /> });
    const { rerender } = render(draw(props()));
    fireEvent.click(screen.getByRole('button'));
    expect(drawn).toHaveBeenCalledTimes(1);
    rerender(draw(props()));
    expect(drawn).toHaveBeenCalledTimes(1);
    rerender(draw({ stretch: stretch(3), children: () => <Row key="new" /> }));
    expect(drawn).toHaveBeenCalledTimes(2);
  });
});

describe('the live stretch', () => {
  it('says what the agent does, after how many steps, and for how long', () => {
    const { rerender } = render(draw({ stretch: stretch(10), status: THINKING }));
    expect(screen.getByRole('button')).toHaveTextContent(/^Thinking…, after 10 steps$/);
    expect(screen.getByRole('timer', { name: 'Elapsed activity time' })).toHaveTextContent('58s');
    expect(screen.getByRole('button')).not.toContainElement(screen.getByRole('timer'));

    rerender(draw({ stretch: stretch(1), status: THINKING }));
    expect(screen.getByRole('button')).toHaveTextContent(/^Thinking…, after 1 step$/);
    rerender(draw({ stretch: stretch(0, 0, []), status: THINKING }));
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.queryByText(/after/)).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(/^Thinking…$/);
  });

  it('names a running call by its title, and does not count it as done', () => {
    const rows = [step('a'), step('b', 'waiting')];
    const { rerender } = render(draw({ stretch: stretch(2, 0, rows), status: running('b') }));
    expect(screen.getByRole('button')).toHaveTextContent(/^Title of b, after 1 step$/);

    rerender(draw({ stretch: stretch(1, 0, [step('b', 'waiting')]), status: running('b') }));
    expect(screen.getByRole('button')).toHaveTextContent(/^Title of b$/);
  });

  it('announces the activity politely, outside the toggle and without the clock', () => {
    render(draw({ stretch: stretch(10), status: THINKING }));
    const region = screen.getByRole('status', { name: 'Agent status' });
    expect(region).toHaveTextContent(/^Thinking…$/);
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(region).toHaveAttribute('aria-atomic', 'true');
    expect(screen.getByRole('button')).not.toContainElement(region);
  });

  it('holds each activity long enough to read, and ends at once', () => {
    HTMLElement.prototype.animate = vi.fn();
    const rows = [step('a'), step('b', 'waiting')];
    const { rerender } = render(draw({ stretch: stretch(1), status: THINKING }));
    rerender(draw({ stretch: stretch(2, 0, rows), status: running('b') }));
    expect(screen.getByRole('status')).toHaveTextContent('Thinking…');
    act(() => vi.advanceTimersByTime(300));
    expect(screen.getByRole('status')).toHaveTextContent('Title of b');

    rerender(draw({ stretch: stretch(2), completed: true }));
    expect(screen.getByRole('button', { name: '2 steps' })).toHaveClass('ui-enter');
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('stays open as it grows, settles, and is drawn again', () => {
    const view = (props: Parameters<typeof draw>[0], shown = true) => (
      <RowDisclosureProvider>{shown ? draw(props) : null}</RowDisclosureProvider>
    );
    const { rerender } = render(view({ stretch: stretch(1), status: THINKING }));
    const line = screen.getByRole('button');
    fireEvent.click(line);
    rerender(view({ stretch: stretch(2, 0, [step('a'), step('b')]), status: THINKING }));
    expect(screen.getByText('The rows')).toBeVisible();
    rerender(view({ stretch: stretch(2), completed: true }));
    expect(screen.getByRole('button', { name: '2 steps' })).toBe(line);
    expect(screen.getByText('The rows')).toBeVisible();

    rerender(view({ stretch: stretch(2) }, false));
    rerender(view({ stretch: stretch(2), completed: true }));
    expect(screen.getByText('The rows')).toBeVisible();
    // As the reader left it, so simply there.
    expect(screen.getByText('The rows').parentElement).not.toHaveClass('ui-enter');
  });

  it('keeps one height between live and settled', () => {
    const { rerender } = render(draw({ stretch: stretch(1), status: THINKING }));
    const heights = () =>
      screen
        .getByRole('button')
        .className.split(' ')
        .filter((name) => /min-h|leading/.test(name));
    const live = heights();
    expect(live).toContain('min-h-11');
    rerender(draw({ stretch: stretch(1) }));
    expect(heights()).toEqual(live);
  });
});
