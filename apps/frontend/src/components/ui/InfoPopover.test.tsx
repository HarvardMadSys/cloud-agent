// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { InfoPopover } from './InfoPopover';

afterEach(cleanup);

function show() {
  render(
    <>
      <InfoPopover label="About Token stats">Estimated from stored text.</InfoPopover>
      <p>Elsewhere</p>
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
});
