// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CodeBox } from './CodeBox';

/** jsdom lays nothing out: the box is `shown` tall and what is in it `whole`. */
function lay(shown: number, whole: number) {
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(shown);
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(whole);
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('CodeBox', () => {
  it('is a stop for Tab while it scrolls, under its name', () => {
    lay(160, 400);
    render(<CodeBox label="Install script">npm ci</CodeBox>);
    const box = screen.getByRole('group', { name: 'Install script' });
    expect(box.textContent).toBe('npm ci');
    expect(box.tabIndex).toBe(0);
    expect(box).toHaveClass('ui-focus-ring');
  });

  it('is none while all of it shows', () => {
    lay(20, 20);
    const view = render(<CodeBox label="Output">1</CodeBox>);
    expect(screen.getByRole('group', { name: 'Output' }).tabIndex).toBe(-1);
    // More of an output that is still arriving.
    lay(160, 400);
    view.rerender(<CodeBox label="Output">{'1\n2\n3'}</CodeBox>);
    expect(screen.getByRole('group', { name: 'Output' }).tabIndex).toBe(0);
  });
});
