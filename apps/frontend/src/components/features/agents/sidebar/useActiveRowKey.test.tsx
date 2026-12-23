// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { openSection, provideSectionNavigation, settleSectionOpening } from '../sectionOpening';
import { openTask, resetTaskOpenings, settleTaskOpening } from '../taskOpening';
import { ARCHIVED_ROW, markedRow, useActiveRowKey } from './useActiveRowKey';
import type { SidebarConversation } from './useConversationList';

function row(key: string, jobIds: string[]): SidebarConversation {
  return { key, jobIds, job: { id: jobIds[0] }, archived: false } as SidebarConversation;
}
const ROWS = new Map([
  ['thread-a', row('thread-a', ['a-2', 'a-1'])],
  ['thread-b', row('thread-b', ['b-1'])],
  ['thread-c', row('thread-c', ['c-1'])],
]);

/** Under StrictMode, which renders twice and discards one, as React may. */
function render(pathname: string, shown: string | null) {
  return renderHook((props) => useActiveRowKey(props.shown, props.pathname, ROWS), {
    initialProps: { shown, pathname },
    wrapper: StrictMode,
  });
}

afterEach(() => act(() => resetTaskOpenings()));

describe('the row the sidebar marks as open', () => {
  it('is the page’s own row while nothing is being opened', () => {
    expect(render('/a-2', 'thread-a').result.current).toBe('thread-a');
  });

  it('is the row being opened from the click until the address moves', () => {
    const hook = render('/a-2', 'thread-a');
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    expect(hook.result.current).toBe('thread-b');
    hook.rerender({ pathname: '/b-1', shown: 'thread-b' });
    expect(hook.result.current).toBe('thread-b');
    act(() => settleTaskOpening(1));
    expect(hook.result.current).toBe('thread-b');
  });

  it('is none while Archived is being opened, and the page’s own again if it is not reached', () => {
    const stop = provideSectionNavigation(() => undefined);
    const hook = render('/a-2', 'thread-a');
    act(() => void openSection('/archived'));
    expect(hook.result.current).toBeNull();
    act(settleSectionOpening);
    expect(hook.result.current).toBe('thread-a');
    act(stop);
  });

  it('goes back to the address once it has moved, even to where the opening began', () => {
    const hook = render('/a-2', 'thread-a');
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    hook.rerender({ pathname: '/', shown: null });
    expect(hook.result.current).toBeNull();
    // Back before the opened page has read its task, which then never settles.
    hook.rerender({ pathname: '/a-2', shown: 'thread-a' });
    expect(hook.result.current).toBe('thread-a');
  });

  it('keeps the latest click’s row while an earlier click’s page arrives late', () => {
    const hook = render('/c-1', 'thread-c');
    act(() => openTask({ jobId: 'a-2', title: 'Task a' }));
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    expect(hook.result.current).toBe('thread-b');
    // The first click's navigation commits after the second click.
    hook.rerender({ pathname: '/a-2', shown: 'thread-a' });
    expect(hook.result.current).toBe('thread-b');
    hook.rerender({ pathname: '/b-1', shown: 'thread-b' });
    expect(hook.result.current).toBe('thread-b');
    hook.rerender({ pathname: '/a-2', shown: 'thread-a' });
    expect(hook.result.current).toBe('thread-a');
  });

  it('gives way to the address when the reader leaves an earlier click’s late page', () => {
    const hook = render('/c-1', 'thread-c');
    act(() => openTask({ jobId: 'a-2', title: 'Task a' }));
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    hook.rerender({ pathname: '/a-2', shown: 'thread-a' });
    expect(hook.result.current).toBe('thread-b');
    hook.rerender({ pathname: '/settings', shown: null });
    expect(hook.result.current).toBeNull();
    hook.rerender({ pathname: '/a-2', shown: 'thread-a' });
    expect(hook.result.current).toBe('thread-a');
  });

  it('counts a page as late only for a click its address had not reached', () => {
    const hook = render('/c-1', 'thread-c');
    act(() => openTask({ jobId: 'a-2', title: 'Task a' }));
    hook.rerender({ pathname: '/a-2', shown: 'thread-a' });
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    expect(hook.result.current).toBe('thread-b');
    // The reader opens the conversation's earlier turn: not a late page, as
    // the address had already reached the first click's task.
    hook.rerender({ pathname: '/a-1', shown: 'thread-a' });
    expect(hook.result.current).toBe('thread-a');
  });

  it('is the page’s own row while an opening that began before the sidebar is under way', () => {
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    const hook = render('/a-2', 'thread-a');
    expect(hook.result.current).toBe('thread-a');
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    expect(hook.result.current).toBe('thread-b');
  });

  it('follows a later opening, and keeps the page’s row for a task no row holds', () => {
    const hook = render('/a-2', 'thread-a');
    act(() => openTask({ jobId: 'b-1', title: 'Task b' }));
    act(() => openTask({ jobId: 'a-1', title: 'Task a' }));
    expect(hook.result.current).toBe('thread-a');
    act(() => openTask({ jobId: 'created', title: 'A new task' }));
    expect(hook.result.current).toBe('thread-a');
  });
});

describe('markedRow', () => {
  it('is the open task’s row, and Archived only where no task is open', () => {
    expect(markedRow('task', '/task')).toBe('task');
    expect(markedRow(null, '/archived')).toBe(ARCHIVED_ROW);
    expect(markedRow('task', '/archived')).toBe('task');
    expect(markedRow(null, '/')).toBeNull();
  });
});
