// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { useRef, useState, type MutableRefObject, type ReactNode } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { OpeningContext, type Opening, type TypedTask } from '../opening';
import { useTypedTask } from './useTypedTask';

const typed = (changes: Partial<TypedTask> = {}): TypedTask => ({
  userId: 'alice',
  text: 'Fix the login page',
  start: 4,
  end: 7,
  focused: true,
  ...changes,
});

function Box({ draft }: { draft: string }) {
  const box = useRef<HTMLTextAreaElement>(null);
  const [task, setTask] = useState(draft);
  useTypedTask(box, 'alice', task, setTask);
  return <textarea ref={box} value={task} onChange={(event) => setTask(event.target.value)} />;
}

function open(left: TypedTask | null, draft = '') {
  const opening: MutableRefObject<Opening> = { current: { drawn: true, typed: left } };
  const wrapper = ({ children }: { children: ReactNode }) => (
    <OpeningContext.Provider value={opening}>{children}</OpeningContext.Provider>
  );
  const view = render(<Box draft={draft} />, { wrapper });
  const box = screen.getByRole<HTMLTextAreaElement>('textbox');
  return { box, opening, again: () => view.rerender(<Box draft={draft} />) };
}

afterEach(cleanup);

describe('useTypedTask', () => {
  it('takes over the text, the selection and the focus', () => {
    const { box } = open(typed());
    expect(box).toHaveValue('Fix the login page');
    expect(box).toHaveFocus();
    expect([box.selectionStart, box.selectionEnd]).toEqual([4, 7]);
  });

  it('keeps a saved draft, and puts the new words after it', () => {
    const { box } = open(typed(), 'An earlier draft\n');
    expect(box).toHaveValue('An earlier draft\n\nFix the login page');
    expect(box.value.slice(box.selectionStart, box.selectionEnd)).toBe('the');
  });

  it('leaves the focus where it is when it was not in the box', () => {
    const { box } = open(typed({ focused: false }));
    expect(box).toHaveValue('Fix the login page');
    expect(box).not.toHaveFocus();
  });

  it('changes nothing when nothing was typed', () => {
    expect(open(typed({ text: '', start: 0, end: 0 }), 'Draft').box).toHaveValue('Draft');
    cleanup();
    expect(open(null, 'Draft').box).toHaveValue('Draft');
  });

  it('never gives one account the words typed as another', () => {
    const { box, opening } = open(typed({ userId: 'bob' }));
    expect(box).toHaveValue('');
    expect(opening.current.typed).toBeNull();
  });

  it('takes the text over once', () => {
    const { box, again } = open(typed());
    again();
    expect(box).toHaveValue('Fix the login page');
  });
});
