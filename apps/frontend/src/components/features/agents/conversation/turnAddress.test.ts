// @vitest-environment jsdom
import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { conversationAt, onTaskPage, showTask, showTurn, useTaskPageAddress } from './turnAddress';

const address = () => window.location.href.slice(window.location.origin.length);

describe('the next turn of the conversation', () => {
  beforeEach(() => window.history.replaceState(null, '', '/turn-1?view=context#latest'));

  it('takes the place of the turn in the address, and is the same page', () => {
    const { length } = window.history;
    showTurn('turn-2', 'turn-1');
    expect(address()).toBe('/turn-2?view=context#latest');
    // The row on screen can be a turn behind the address.
    showTurn('turn-3', 'turn-1');
    expect(address()).toBe('/turn-3?view=context#latest');
    expect(window.history.length).toBe(length);
    expect(conversationAt('turn-3')).toBe(conversationAt('turn-1'));
    expect(conversationAt('another-task')).not.toBe(conversationAt('turn-1'));
  });

  it('does not take the address of another task the reader has moved to', () => {
    showTask('task-b');
    showTurn('turn-9', 'turn-1');
    expect(address()).toBe('/task-b');
    expect(conversationAt('turn-9')).toBe('turn-9');
  });
});

describe('another task', () => {
  it('adds an entry to go back from, once', () => {
    window.history.replaceState(null, '', '/task-a?view=context');
    const { length } = window.history;
    showTask('task-b');
    showTask('task-b');
    expect(address()).toBe('/task-b');
    expect(window.history.length).toBe(length + 1);
  });

  it('moves in place only while the router is at the task route', () => {
    const shell = renderHook((atTask: boolean) => useTaskPageAddress(atTask), {
      initialProps: false,
    });
    expect(onTaskPage()).toBe(false);
    shell.rerender(true);
    expect(onTaskPage()).toBe(true);
    shell.rerender(false);
    expect(onTaskPage()).toBe(false);
    shell.rerender(true);
    shell.unmount();
    expect(onTaskPage()).toBe(false);
  });
});
