// @vitest-environment jsdom
import { act, cleanup, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  clearComposerDrafts,
  composerDraftStorageKey,
  useComposerDraftStore,
  useComposerDraftValue,
  type ComposerDraftStore,
} from './useComposerDraft';
import { NEW_TASK_DRAFT } from './newTaskDraft';

/** The draft with its text, for a hook that reads both. */
function useComposerDraft(options: Parameters<typeof useComposerDraftStore>[0]) {
  const draft = useComposerDraftStore(options);
  return { ...draft, value: useComposerDraftValue(draft) };
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('composer drafts', () => {
  it('restores exact text after a composer remounts', () => {
    const first = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => first.result.current.setValue('  Continue this task\nwith these details.  '));
    first.unmount();
    const next = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    expect(next.result.current.value).toBe('  Continue this task\nwith these details.  ');
  });

  it('isolates accounts and chats immediately and restores a draft on return', () => {
    const hook = renderHook((scope) => useComposerDraft(scope), {
      initialProps: { userId: 'alice', threadId: 'first' },
    });
    act(() => hook.result.current.setValue('Alice’s first draft'));
    const firstSetter = hook.result.current.setValue;
    hook.rerender({ userId: 'bob', threadId: 'first' });
    expect(hook.result.current.value).toBe('');
    act(() => hook.result.current.setValue('Bob’s draft'));
    act(() => firstSetter((value) => `${value}, updated`));
    expect(hook.result.current.value).toBe('Bob’s draft');
    hook.rerender({ userId: 'alice', threadId: 'second' });
    expect(hook.result.current.value).toBe('');
    hook.rerender({ userId: 'alice', threadId: 'first' });
    expect(hook.result.current.value).toBe('Alice’s first draft, updated');
    hook.rerender({ userId: 'bob', threadId: 'first' });
    expect(hook.result.current.value).toBe('Bob’s draft');
  });

  it('captures same-event functional updates and clears only a successfully sent draft', () => {
    const { result } = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => {
      result.current.setValue('Start');
      result.current.setValue((value) => `${value}\nagain`);
      const sent = result.current.capture();
      expect(sent.value).toBe('Start\nagain');
      result.current.acknowledge(sent);
    });
    expect(result.current.value).toBe('');
    const restored = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    expect(restored.result.current.value).toBe('');
  });

  it('keeps typing made while a send is pending, including an edit back to the same text', () => {
    const { result } = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => result.current.setValue('First message'));
    const sent = result.current.capture();
    act(() => result.current.setValue('Next message'));
    act(() => result.current.acknowledge(sent));
    expect(result.current.value).toBe('Next message');
    act(() => result.current.setValue('First message'));
    act(() => result.current.acknowledge(sent));
    expect(result.current.value).toBe('First message');
  });

  it('acknowledges an old chat without clearing the chat opened during the request', () => {
    const hook = renderHook((scope) => useComposerDraft(scope), {
      initialProps: { userId: 'alice', threadId: 'first' },
    });
    act(() => hook.result.current.setValue('Sent from first chat'));
    const sent = hook.result.current.capture();
    hook.rerender({ userId: 'alice', threadId: 'second' });
    act(() => hook.result.current.setValue('Second chat draft'));
    act(() => hook.result.current.acknowledge(sent));
    expect(hook.result.current.value).toBe('Second chat draft');
    hook.rerender({ userId: 'alice', threadId: 'first' });
    expect(hook.result.current.value).toBe('');
  });

  it('preserves edits made by another composer while a request is pending', () => {
    const first = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => first.result.current.setValue('First message'));
    const sent = first.result.current.capture();
    const second = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => second.result.current.setValue('Draft from another tab'));
    act(() => first.result.current.acknowledge(sent));
    expect(first.result.current.value).toBe('Draft from another tab');
    expect(second.result.current.value).toBe('Draft from another tab');
  });

  it('does not clear a new copy of the same text after a sent draft was cleared and recreated', () => {
    const first = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => first.result.current.setValue('Repeat this message'));
    const sent = first.result.current.capture();
    const second = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => second.result.current.acknowledge(second.result.current.capture()));
    second.unmount();
    const third = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => third.result.current.setValue('Repeat this message'));
    act(() => first.result.current.acknowledge(sent));
    expect(first.result.current.value).toBe('Repeat this message');
    expect(third.result.current.value).toBe('Repeat this message');
  });

  it('clears a composer opened again while its send was out, once the send lands', () => {
    const left = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => left.result.current.setValue('Send this once'));
    const sent = left.result.current.capture();
    const { acknowledge } = left.result.current;
    left.unmount();
    const reopened = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    const other = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'other' }));
    act(() => other.result.current.setValue('Send this once'));
    expect(reopened.result.current.value).toBe('Send this once');
    act(() => acknowledge(sent));
    expect(reopened.result.current.value).toBe('');
    expect(other.result.current.value).toBe('Send this once');
  });

  it('clears a composer opened again when its send lands before the composer listens', () => {
    const left = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => left.result.current.setValue('Send this once'));
    const sent = left.result.current.capture();
    const { acknowledge } = left.result.current;
    left.unmount();
    let landed = false;
    const reopened = renderHook(() => {
      const draft = useComposerDraft({ userId: 'alice', threadId: 'chat' });
      // The send answers after this render read the draft, and before the
      // composer's effects have run.
      if (!landed) {
        landed = true;
        acknowledge(sent);
      }
      return draft;
    });
    expect(reopened.result.current.value).toBe('');
  });

  it('says that a sent text is gone when choices stay, before the composer listens', () => {
    const options = {
      userId: 'alice',
      threadId: 'new-task',
      place: NEW_TASK_DRAFT,
      onSentElsewhere: vi.fn(),
    };
    const draftOf = (task: string, branch: string) =>
      JSON.stringify({
        task,
        repo: 'owner/repo',
        runtime: 'claude-code',
        chosenModel: '',
        chosenModelConnectionId: '',
        effort: '',
        branch,
        plugins: [],
      });
    const left = renderHook(() => useComposerDraft(options));
    act(() => left.result.current.setValue(draftOf('Send this once', 'main')));
    const sent = left.result.current.capture();
    const { acknowledge } = left.result.current;
    act(() => left.result.current.hold(sent));
    act(() => left.result.current.setValue(draftOf('', 'dev')));
    left.unmount();
    const shown: string[] = [];
    const reopened = renderHook(() => {
      const draft = useComposerDraft(options);
      shown.push(draft.value);
      if (shown.length === 1) acknowledge(sent);
      return draft;
    });
    expect(shown[0]).toBe(draftOf('Send this once', 'dev'));
    expect(reopened.result.current.value).toBe(draftOf('', 'dev'));
    expect(options.onSentElsewhere).toHaveBeenCalledOnce();
  });

  it('keeps what a composer opened again typed while the send it showed was out', () => {
    const left = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => left.result.current.setValue('Send this once'));
    const sent = left.result.current.capture();
    const { acknowledge } = left.result.current;
    left.unmount();
    const reopened = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => reopened.result.current.setValue('Typed after coming back'));
    act(() => acknowledge(sent));
    expect(reopened.result.current.value).toBe('Typed after coming back');
  });

  it('works in memory when browser storage is blocked', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage denied');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Storage denied');
    });
    const hook = renderHook((scope) => useComposerDraft(scope), {
      initialProps: { userId: 'alice', threadId: 'first' },
    });
    act(() => hook.result.current.setValue('Still editable'));
    hook.rerender({ userId: 'alice', threadId: 'second' });
    expect(hook.result.current.value).toBe('');
    hook.rerender({ userId: 'alice', threadId: 'first' });
    expect(hook.result.current.value).toBe('Still editable');
    act(() => hook.result.current.acknowledge(hook.result.current.capture()));
    expect(hook.result.current.value).toBe('');
  });

  it('ignores malformed saved data and never stores anonymous drafts under a shared account', () => {
    localStorage.setItem(composerDraftStorageKey('alice', 'chat'), '{broken');
    const restored = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    expect(restored.result.current.value).toBe('');
    const write = vi.spyOn(Storage.prototype, 'setItem');
    const anonymous = renderHook(() => useComposerDraft({ threadId: 'chat' }));
    act(() => anonymous.result.current.setValue('Private to this mounted composer'));
    expect(anonymous.result.current.value).toBe('Private to this mounted composer');
    expect(write).not.toHaveBeenCalled();
  });

  it('forgets only the signed-out account’s drafts, on screen and saved', () => {
    const sentElsewhere = vi.fn();
    const alice = renderHook(() =>
      useComposerDraft({ userId: 'alice', threadId: 'chat', onSentElsewhere: sentElsewhere }),
    );
    const bob = renderHook(() => useComposerDraft({ userId: 'bob', threadId: 'chat' }));
    act(() => alice.result.current.setValue('Alice’s unsent task'));
    act(() => bob.result.current.setValue('Bob’s unsent task'));
    const sent = alice.result.current.capture();

    act(() => clearComposerDrafts('alice'));

    expect(alice.result.current.value).toBe('');
    expect(sentElsewhere).toHaveBeenCalledOnce();
    expect(localStorage.getItem(composerDraftStorageKey('alice', 'chat'))).toBeNull();
    expect(bob.result.current.value).toBe('Bob’s unsent task');
    expect(localStorage.getItem(composerDraftStorageKey('bob', 'chat'))).not.toBeNull();
    // A send that answers after the sign-out saves nothing again.
    act(() => alice.result.current.acknowledge(sent));
    expect(localStorage.getItem(composerDraftStorageKey('alice', 'chat'))).toBeNull();
  });

  it('does not bring back a signed-out account’s draft held for another chat', () => {
    const hook = renderHook((scope) => useComposerDraft(scope), {
      initialProps: { userId: 'alice', threadId: 'first' },
    });
    act(() => hook.result.current.setValue('Held for the first chat'));
    hook.rerender({ userId: 'alice', threadId: 'second' });

    act(() => clearComposerDrafts('alice'));
    hook.rerender({ userId: 'alice', threadId: 'first' });

    expect(hook.result.current.value).toBe('');
  });
});

describe('a draft read by its composer alone', () => {
  const draws = { page: 0, composer: 0 };
  let store: ComposerDraftStore;

  function Composer({ draft }: { draft: ComposerDraftStore }) {
    draws.composer += 1;
    return <textarea aria-label="Draft" value={useComposerDraftValue(draft)} readOnly />;
  }

  function Page({ onDraw }: { onDraw?: () => void }) {
    draws.page += 1;
    store = useComposerDraftStore({ userId: 'alice', threadId: 'chat' });
    onDraw?.();
    return <Composer draft={store} />;
  }

  const shown = () => (screen.getByLabelText('Draft') as HTMLTextAreaElement).value;

  beforeEach(() => {
    draws.page = 0;
    draws.composer = 0;
  });

  it('draws the composer and not the page that holds the draft', () => {
    render(<Page />);
    act(() => store.setValue('Hel'));
    act(() => store.setValue((value) => `${value}lo`));
    expect(shown()).toBe('Hello');
    expect(draws).toEqual({ page: 1, composer: 3 });

    const sent = store.capture();
    expect(sent.value).toBe('Hello');
    act(() => store.acknowledge(sent));
    expect(shown()).toBe('');
    expect(draws.page).toBe(1);
  });

  it('clears the composer when a send lands before the page listens', () => {
    const left = renderHook(() => useComposerDraft({ userId: 'alice', threadId: 'chat' }));
    act(() => left.result.current.setValue('Send this once'));
    const sent = left.result.current.capture();
    const { acknowledge } = left.result.current;
    left.unmount();
    let landed = false;
    render(
      <Page
        onDraw={() => {
          // The send answers after the page read the draft, before its effects.
          if (landed) return;
          landed = true;
          acknowledge(sent);
        }}
      />,
    );
    expect(shown()).toBe('');
  });
});

describe('a draft held while its send is out', () => {
  function useDraft(threadId = 'chat') {
    const draft = useComposerDraftStore({ userId: 'alice', threadId });
    return { ...draft, value: useComposerDraftValue(draft) };
  }
  const saved = () =>
    JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'chat')) ?? 'null')?.value;

  it('empties the box at once and keeps the text in storage until the send lands', () => {
    const { result } = renderHook(() => useDraft());
    act(() => result.current.setValue('Send this once'));
    const sent = result.current.capture();
    act(() => result.current.hold(sent));
    expect(result.current.value).toBe('');
    // A reload during the send still has the text.
    expect(saved()).toBe('Send this once');
    expect(renderHook(() => useDraft()).result.current.value).toBe('Send this once');

    act(() => result.current.acknowledge(sent));
    expect(result.current.value).toBe('');
    expect(saved()).toBe('');
  });

  it('puts a failed send back in the box, ahead of what was typed since', () => {
    const { result } = renderHook(() => useDraft());
    act(() => result.current.setValue('Send this once'));
    const first = result.current.capture();
    act(() => result.current.hold(first));
    act(() => result.current.restore(first));
    expect(result.current.value).toBe('Send this once');
    expect(saved()).toBe('Send this once');
    // Answered already: a late acknowledgement leaves the text that came back.
    act(() => result.current.acknowledge(first));
    expect(result.current.value).toBe('Send this once');

    const second = result.current.capture();
    act(() => result.current.hold(second));
    act(() => result.current.setValue('And this'));
    act(() => result.current.restore(second));
    expect(result.current.value).toBe('Send this once\n\nAnd this');
    expect(saved()).toBe('Send this once\n\nAnd this');
  });

  it('stores a held message with what is typed after it, until it has gone', () => {
    const { result } = renderHook(() => useDraft());
    act(() => result.current.setValue('Send this once'));
    const sent = result.current.capture();
    act(() => result.current.hold(sent));
    act(() => result.current.setValue('And this'));
    expect(result.current.value).toBe('And this');
    expect(saved()).toBe('Send this once\n\nAnd this');

    act(() => result.current.acknowledge(sent));
    expect(result.current.value).toBe('And this');
    expect(saved()).toBe('And this');
  });

  it('takes a held message that has gone out of the box of a chat opened again', () => {
    const left = renderHook(() => useDraft());
    act(() => left.result.current.setValue('Send this once'));
    const sent = left.result.current.capture();
    act(() => left.result.current.hold(sent));
    act(() => left.result.current.setValue('And this'));
    left.unmount();
    const { result } = renderHook(() => useDraft());
    expect(result.current.value).toBe('Send this once\n\nAnd this');
    act(() => left.result.current.acknowledge(sent));
    expect(result.current.value).toBe('And this');
    expect(saved()).toBe('And this');
  });

  it('keeps what was typed while a held send was out once it lands', () => {
    const { result } = renderHook(() => useDraft());
    act(() => result.current.setValue('Send this once'));
    const sent = result.current.capture();
    act(() => result.current.hold(sent));
    act(() => result.current.setValue('Next message'));
    act(() => result.current.acknowledge(sent));
    expect(result.current.value).toBe('Next message');
    act(() => result.current.restore(sent));
    expect(result.current.value).toBe('Next message');
  });

  it('holds nothing when the draft changed after it was captured', () => {
    const { result } = renderHook(() => useDraft());
    act(() => result.current.setValue('Send this once'));
    const sent = result.current.capture();
    act(() => result.current.setValue('Edited before the send'));
    act(() => result.current.hold(sent));
    expect(result.current.value).toBe('Edited before the send');
    act(() => result.current.restore(sent));
    expect(result.current.value).toBe('Edited before the send');
  });

  it.each([false, true])(
    'writes nothing back when a send fails after a sign-out (page left: %s)',
    (left) => {
      const { result, unmount } = renderHook(() => useDraft());
      act(() => result.current.setValue('Send this once'));
      const { hold, restore, capture } = result.current;
      const sent = capture();
      act(() => hold(sent));
      if (left) unmount();
      act(() => clearComposerDrafts('alice'));
      if (!left) act(() => result.current.setValue('Typed since'));
      act(() => restore(sent));
      expect(saved()).toBe(left ? undefined : 'Typed since');
    },
  );
});
