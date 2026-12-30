// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { RowMenu } from './RowMenu';

afterEach(cleanup);

function renderMenu(disabled = false) {
  const onSelect = vi.fn();
  render(
    <RowMenu
      label="More actions for Product name"
      disabled={disabled}
      items={[
        { label: 'Restore default…', name: 'Restore default for Product name', onSelect },
        { label: 'Copy', onSelect: vi.fn() },
      ]}
    />,
  );
  return { onSelect, trigger: screen.getByLabelText('More actions for Product name') };
}

describe('RowMenu', () => {
  it('opens from the trigger with ArrowDown and closes on Escape with focus restored', () => {
    const { trigger } = renderMenu();
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    const menu = screen.getByRole('menu', { name: 'More actions for Product name' });
    expect(menu).toBeInTheDocument();
    const action = screen.getByRole('menuitem', { name: 'Restore default for Product name' });
    expect(action).toHaveFocus();
    expect(action).toHaveTextContent('Restore default…');
    expect(screen.getByRole('menuitem', { name: 'Copy' })).not.toHaveAttribute('aria-label');

    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('hands the trigger to the action, with the focus on it again', () => {
    const { onSelect, trigger } = renderMenu();
    fireEvent.click(trigger);
    onSelect.mockImplementation(() => expect(trigger).toHaveFocus());
    fireEvent.click(screen.getByRole('menuitem', { name: 'Restore default for Product name' }));
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(trigger);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('leads to a page with a link, which a new tab can open too', () => {
    render(
      <RowMenu
        label="Actions for elm"
        items={[
          { label: 'Open server', href: '/admin/servers/elm' },
          { label: 'Open user', href: '/admin/users/ada', disabled: true },
        ]}
      />,
    );
    const trigger = screen.getByLabelText('Actions for elm');
    fireEvent.click(trigger);
    expect(screen.getByRole('menuitem', { name: 'Open user' })).toBeDisabled();
    const link = screen.getByRole('menuitem', { name: 'Open server' });
    expect(link).toHaveAttribute('href', '/admin/servers/elm');
    expect(link).toHaveFocus();
    link.addEventListener('click', (event) => event.preventDefault());
    fireEvent.click(link);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('does not open while it is disabled', () => {
    const { trigger } = renderMenu(true);
    expect(trigger).toBeDisabled();
    fireEvent.click(trigger);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('keeps the focus when an update takes the item that has it', () => {
    const menu = (...labels: string[]) => (
      <RowMenu
        label="More actions"
        items={labels.map((label) => ({ label, onSelect: vi.fn(), disabled: label === 'Off' }))}
      />
    );
    const { rerender } = render(menu('Pause', 'Copy', 'Remove'));
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Copy' })).toHaveFocus();

    rerender(menu('Pause', 'Remove'));
    expect(screen.getByRole('menuitem', { name: 'Remove' })).toHaveFocus();
    rerender(menu('Pause'));
    expect(screen.getByRole('menuitem', { name: 'Pause' })).toHaveFocus();
    rerender(menu('Off'));
    expect(screen.getByRole('button', { name: 'More actions' })).toHaveFocus();
  });
});
