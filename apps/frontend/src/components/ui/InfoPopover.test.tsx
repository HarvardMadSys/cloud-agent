// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { InfoPopover } from './InfoPopover';

afterEach(cleanup);

function show() {
  render(
    <>
      <InfoPopover label="About Token stats">Estimated from stored text.</InfoPopover>
      <p>Elsewhere</p>
      <button type="button">Next</button>
    </>,
  );
  return screen.getByRole('button', { name: 'About Token stats' });
}

describe('InfoPopover', () => {
  it('opens on a press, says so, and takes focus', () => {
    const button = show();
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    const panel = screen.getByRole('dialog', { name: 'About Token stats' });
    expect(panel).toHaveTextContent('Estimated from stored text.');
    expect(panel).toHaveFocus();
  });

  it.each(['Escape', 'Tab'])('closes on %s and gives focus back to its button', (key) => {
    const button = show();
    fireEvent.click(button);
    fireEvent.keyDown(screen.getByRole('dialog'), { key });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('goes through the links in it by Tab, then back to its button', () => {
    render(
      <InfoPopover label="About archives">
        Kept in S3. <a href="https://example.test/guide">Learn more</a> or see{' '}
        <a href="https://example.test/s3">S3</a>.
      </InfoPopover>,
    );
    const button = screen.getByRole('button', { name: 'About archives' });
    fireEvent.click(button);
    const [guide, storage] = screen.getAllByRole('link');
    const tab = (shiftKey = false) =>
      fireEvent.keyDown(document.activeElement!, { key: 'Tab', shiftKey });
    tab();
    expect(guide).toHaveFocus();
    tab();
    expect(storage).toHaveFocus();
    tab(true);
    expect(guide).toHaveFocus();
    tab();
    tab();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('takes an Escape pressed with nothing focused, which would reach the page', () => {
    const button = show();
    fireEvent.click(button);
    act(() => (document.activeElement as HTMLElement).blur());
    expect(document.body).toHaveFocus();
    expect(fireEvent.keyDown(document.body, { key: 'Escape' })).toBe(false);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('closes on a second press and on a press outside, not on one inside', () => {
    const button = show();
    fireEvent.click(button);
    fireEvent.click(button);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.click(button);
    fireEvent.pointerDown(screen.getByRole('dialog'));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.pointerDown(screen.getByText('Elsewhere'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('closes when focus goes elsewhere, and leaves it there', () => {
    fireEvent.click(show());
    const next = screen.getByRole('button', { name: 'Next' });
    act(() => next.focus());
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(next).toHaveFocus();
  });
});
