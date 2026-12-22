// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { announce } from '@/lib/announce';
import { COPY_HOLD_MS, CopyMark, useCopy } from './CopyFeedback';

const writeText = vi.fn();

function Copy() {
  const { state, copy } = useCopy();
  return (
    <button type="button" data-state={state} onClick={() => void copy('text')}>
      <CopyMark copied={state === 'copied'} />
      Copy
    </button>
  );
}
const button = () => screen.getByRole('button');
const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.useFakeTimers();
  writeText.mockReset().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('useCopy', () => {
  it('confirms for the hold, which a second press starts again', async () => {
    render(<Copy />);
    fireEvent.click(button());
    await pass(0);
    expect(button().dataset.state).toBe('copied');
    await pass(COPY_HOLD_MS - 100);
    fireEvent.click(button());
    await pass(COPY_HOLD_MS - 100);
    expect(button().dataset.state).toBe('copied');
    await pass(100);
    expect(button().dataset.state).toBe('idle');
  });

  it('says a copy failed until the next press', async () => {
    writeText.mockRejectedValueOnce(new Error('refused'));
    render(<Copy />);
    fireEvent.click(button());
    await pass(COPY_HOLD_MS * 2);
    expect(button().dataset.state).toBe('failed');
    fireEvent.click(button());
    await pass(0);
    expect(button().dataset.state).toBe('copied');
  });

  it('leaves no timer behind a control that is gone', async () => {
    const view = render(<Copy />);
    fireEvent.click(button());
    view.unmount();
    await pass(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('CopyMark', () => {
  it('draws the first icon in place, and moves only after a press', async () => {
    const { container } = render(<Copy />);
    expect(container.querySelector('.ui-icon-in')).toBeNull();
    fireEvent.click(button());
    await pass(0);
    const [copy, check] = container.querySelectorAll('svg');
    expect(check.classList).toContain('ui-icon-in');
    expect(copy.classList).toContain('opacity-0');
    await pass(COPY_HOLD_MS);
    expect(copy.classList).toContain('ui-icon-in');
    expect(check.classList).toContain('opacity-0');
  });
});

describe('announce', () => {
  it('says the same words again, from one region, in the open dialog', async () => {
    announce('Copied');
    const region = document.querySelector<HTMLElement>('body > [role="status"]')!;
    await pass(50);
    expect(region.textContent).toBe('Copied');
    announce('Copied');
    expect(region.textContent).toBe('');
    await pass(50);
    expect(region.textContent).toBe('Copied');

    const dialog = document.createElement('div');
    dialog.setAttribute('aria-modal', 'true');
    document.body.append(dialog);
    announce('Copied');
    expect(region.parentElement).toBe(dialog);
    // The dialog closes and takes the region with it.
    dialog.remove();
    announce('Copied');
    expect(region.parentElement).toBe(document.body);
    expect(document.querySelectorAll('[role="status"]')).toHaveLength(1);
  });
});
