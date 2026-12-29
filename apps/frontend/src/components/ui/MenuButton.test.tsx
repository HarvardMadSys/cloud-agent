// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { MenuButton } from './MenuButton';

afterEach(cleanup);

function exportButton(busy = false) {
  const csv = vi.fn();
  render(
    <MenuButton
      label="Export"
      note="Up to 5,000 rows."
      busy={busy}
      items={[
        { label: 'CSV', name: 'Export CSV', onSelect: csv },
        { label: 'JSON', name: 'Export JSON', onSelect: vi.fn() },
      ]}
    />,
  );
  return { csv, button: screen.getByRole('button', { name: 'Export' }) };
}

describe('a button with a menu', () => {
  it('opens its actions, with the line that holds for all of them', () => {
    const { button, csv } = exportButton();
    expect(button).toHaveAttribute('aria-haspopup', 'menu');
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('menu', { name: 'Export' })).toHaveAccessibleDescription(
      'Up to 5,000 rows.',
    );
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export CSV' }));
    expect(csv).toHaveBeenCalledOnce();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('opens nothing while it is busy, but can be focused', () => {
    const { button } = exportButton(true);
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toBeEnabled();
    fireEvent.click(button);
    fireEvent.keyDown(button, { key: 'ArrowDown' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('closes its menu when it becomes busy, and has the focus again', () => {
    const items = [{ label: 'CSV', onSelect: vi.fn() }];
    const { rerender } = render(<MenuButton label="Export" items={items} />);
    const button = screen.getByRole('button', { name: 'Export' });
    fireEvent.click(button);
    screen.getByRole('menuitem', { name: 'CSV' }).focus();
    rerender(<MenuButton label="Export" items={items} busy />);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    // It does not open by itself once it is free.
    rerender(<MenuButton label="Export" items={items} />);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
});
