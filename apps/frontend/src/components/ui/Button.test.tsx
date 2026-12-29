// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef, type FormEvent } from 'react';
import { act, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { useAction } from '@/lib/useAction';
import { Button, buttonClass } from './Button';

const button = (name: string) => screen.getByRole('button', { name });
const press = (name: string) => act(async () => button(name).click());

describe('a button', () => {
  it('is no submit button unless it says so', () => {
    render(<Button>Open</Button>);
    expect(button('Open')).toHaveAttribute('type', 'button');
    expect(button('Open')).not.toHaveAttribute('aria-disabled');
  });

  it('does nothing while it is busy or held, and keeps the focus', async () => {
    const onClick = vi.fn();
    const { rerender } = render(<Button onClick={onClick}>Save</Button>);
    button('Save').focus();
    for (const waiting of [{ busy: true }, { held: true }]) {
      rerender(
        <Button onClick={onClick} {...waiting}>
          Save
        </Button>,
      );
      await press('Save');
      expect(button('Save')).toHaveFocus();
      expect(button('Save')).toHaveAttribute('aria-disabled', 'true');
    }
    expect(onClick).not.toHaveBeenCalled();
    rerender(
      <Button onClick={onClick} busy={false}>
        Save
      </Button>,
    );
    await press('Save');
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('does not submit its form while busy', async () => {
    const onSubmit = vi.fn((event: FormEvent) => event.preventDefault());
    const form = (busy: boolean) => (
      <form onSubmit={onSubmit}>
        <Button type="submit" busy={busy}>
          Send
        </Button>
      </form>
    );
    const { rerender } = render(form(true));
    await press('Send');
    expect(onSubmit).not.toHaveBeenCalled();
    rerender(form(false));
    await press('Send');
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it('in a list, is busy in the row that was pressed and held in the others', async () => {
    const answers: (() => void)[] = [];
    const send = vi.fn(() => new Promise<void>((resolve) => answers.push(resolve)));
    function Rows() {
      const { busy, run } = useAction<string>();
      return ['First', 'Second'].map((row) => (
        <Button
          key={row}
          busy={busy === row}
          held={busy !== false}
          onClick={() => void run(send, row)}
        >
          {row}
        </Button>
      ));
    }
    render(<Rows />);
    await press('First');
    await press('Second');
    expect(send).toHaveBeenCalledTimes(1);
    expect(button('First')).toHaveAttribute('aria-busy', 'true');
    expect(button('Second')).toHaveAttribute('aria-busy', 'false');
    expect(button('Second')).toHaveAttribute('aria-disabled', 'true');
    await act(async () => answers[0]());
    expect(button('Second')).toHaveAttribute('aria-disabled', 'false');
  });

  it('hands on its ref and what it is told about the page', () => {
    const ref = createRef<HTMLButtonElement>();
    render(
      <Button ref={ref} aria-expanded={false} data-focus="menu">
        More
      </Button>,
    );
    expect(ref.current).toBe(button('More'));
    expect(ref.current).toHaveAttribute('data-focus', 'menu');
    expect(ref.current).toHaveAttribute('aria-expanded', 'false');
  });

  it('gives a link the same look', () => {
    render(
      <>
        <Button look="ghost" size="compact">
          Copy
        </Button>
        <a href="#file" className={buttonClass('ghost', 'compact')}>
          Download
        </a>
      </>,
    );
    expect(screen.getByRole('link')).toHaveAttribute('class', button('Copy').className);
  });
});
