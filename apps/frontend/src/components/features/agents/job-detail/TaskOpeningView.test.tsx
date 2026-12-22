// @vitest-environment jsdom
import { cleanup, createEvent, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { TaskOpeningView } from './TaskOpeningView';

const OPENING = { jobId: 'ajob_1', title: 'A task', prompt: 'Do it', repo: null, seq: 1 } as never;
const view = (container: HTMLElement) => container.querySelector('section')!;

afterEach(cleanup);

describe('TaskOpeningView over the conversation it gives way to', () => {
  it('takes the clicks meant for what it hides, and the focus nothing', () => {
    const { container } = render(<TaskOpeningView opening={OPENING} phase="shown" leaving />);
    const section = view(container);
    // An inert element passes clicks through, so the parts are inert and the view is not.
    expect(section.hasAttribute('inert')).toBe(false);
    expect(section.className).not.toContain('pointer-events-none');
    expect(section.getAttribute('aria-hidden')).toBe('true');
    expect([...section.children].map((part) => part.hasAttribute('inert'))).toEqual([true, true]);
    const press = createEvent.mouseDown(section);
    fireEvent(section, press);
    expect(press.defaultPrevented).toBe(true);
  });

  it('lets clicks through once it fades', () => {
    const { container } = render(<TaskOpeningView opening={OPENING} phase="leaving" leaving />);
    expect(view(container).className).toContain('pointer-events-none');
  });

  it('is a page like any other while the task loads', () => {
    const { container } = render(<TaskOpeningView opening={OPENING} phase="shown" />);
    expect(container.querySelector('[inert]')).toBeNull();
    const press = createEvent.mouseDown(view(container));
    fireEvent(view(container), press);
    expect(press.defaultPrevented).toBe(false);
    expect(screen.getByRole('heading', { name: 'A task' })).toBeTruthy();
  });
});
