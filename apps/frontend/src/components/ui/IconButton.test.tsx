// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IconButton } from './IconButton';
import { PaneHeader } from './PaneHeader';

afterEach(cleanup);

describe('IconButton', () => {
  it('has a name, a ref and what its place sets on it', () => {
    const ref = createRef<HTMLButtonElement>();
    const onClick = vi.fn();
    render(
      <IconButton ref={ref} label="Refresh" onClick={onClick} aria-expanded={false} data-row="1">
        <svg />
      </IconButton>,
    );
    const button = screen.getByRole('button', { name: 'Refresh' });
    expect(ref.current).toBe(button);
    expect(button).toHaveAttribute('type', 'button');
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(button).toHaveAttribute('data-row', '1');
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledOnce();
  });
});

describe('PaneHeader', () => {
  it('names the pane, counts what it lists and closes it', () => {
    const onClose = vi.fn();
    const closeRef = createRef<HTMLButtonElement>();
    render(
      <PaneHeader
        eyebrow="Run 2"
        title="Subagents"
        count={3}
        meta="Turn 2"
        actions={<button type="button">Copy link</button>}
        close={{ label: 'Close subagents', onClick: onClose, ref: closeRef }}
      />,
    );
    expect(screen.getByRole('heading', { level: 2, name: 'Subagents' })).toBeInTheDocument();
    for (const words of ['Run 2', '3', 'Turn 2']) expect(screen.getByText(words)).toBeVisible();
    const close = screen.getByRole('button', { name: 'Close subagents' });
    expect(closeRef.current).toBe(close);
    // Tab reaches the pane's actions before the button that closes it.
    expect(screen.getAllByRole('button').at(-1)).toBe(close);
    fireEvent.click(close);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('draws no count where none is given, but does draw 0', () => {
    const close = { label: 'Close', onClick: vi.fn() };
    const view = render(<PaneHeader title="Activity" close={close} />);
    expect(view.container.querySelector('header')).toHaveTextContent(/^Activity$/);
    view.rerender(<PaneHeader title="Activity" count={0} close={close} />);
    expect(screen.getByText('0')).toBeInTheDocument();
  });
});
