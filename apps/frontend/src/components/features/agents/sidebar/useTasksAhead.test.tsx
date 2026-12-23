// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SidebarConversation } from './useConversationList';
import { useTasksAhead } from './useTasksAhead';

const ahead = vi.hoisted(() => ({ want: vi.fn(), stop: vi.fn() }));
vi.mock('../tasksAhead', () => ({ createTasksAhead: () => ahead }));

const rows = new Map<string, SidebarConversation>();
function list(shown = true) {
  return renderHook(
    (props: { shown: boolean; openKey: string }) => useTasksAhead(props.shown, rows, props.openKey),
    { initialProps: { shown, openKey: 'thread-a' } },
  );
}
/** Safari's wait for an idle browser, which jsdom has no other word for either. */
const idle = () => act(async () => void (await vi.advanceTimersByTimeAsync(1_000)));

beforeEach(() => {
  vi.useFakeTimers();
  ahead.want.mockReset();
  ahead.stop.mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Reflect.deleteProperty(navigator, 'connection');
});

describe('the task list', () => {
  it('reads ahead once the browser is idle, and again when its rows or the open task change', async () => {
    const view = list();
    expect(ahead.want).not.toHaveBeenCalled();
    await idle();
    expect(ahead.want).toHaveBeenCalledTimes(1);
    expect(ahead.want.mock.lastCall![1]).toBe('thread-a');
    // Rows that change together are looked at once.
    view.result.current();
    view.result.current();
    await idle();
    expect(ahead.want).toHaveBeenCalledTimes(2);
    view.rerender({ shown: true, openKey: 'thread-b' });
    await idle();
    expect(ahead.want.mock.lastCall![1]).toBe('thread-b');
  });

  it('stops when it is no longer shown, and reads nothing while it is not', async () => {
    const view = list();
    await idle();
    view.rerender({ shown: false, openKey: 'thread-a' });
    expect(ahead.stop).toHaveBeenCalledOnce();
    ahead.want.mockClear();
    view.result.current();
    view.rerender({ shown: false, openKey: 'thread-b' });
    await idle();
    expect(ahead.want).not.toHaveBeenCalled();
  });

  it('reads nothing ahead for a reader who asked to use little data', async () => {
    Object.defineProperty(navigator, 'connection', {
      value: { saveData: true },
      configurable: true,
    });
    list();
    await idle();
    expect(ahead.want).not.toHaveBeenCalled();
  });
});
