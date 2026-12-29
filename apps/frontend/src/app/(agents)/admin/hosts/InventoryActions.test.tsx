// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ComputeCatalog } from '@/lib/api/compute';

import {
  addServerBlocked,
  InventoryActions,
  NO_SECRET_STORE,
  PROVIDERS_UNREAD,
} from './InventoryActions';

const catalog: ComputeCatalog = {
  revision: 0,
  ssh_connection_id: null,
  providers: [
    {
      id: 'existing_ssh',
      label: 'Existing server',
    } as ComputeCatalog['providers'][number],
  ],
  deployment_profiles: [],
  secret_store_configured: true,
};

afterEach(cleanup);

function actions(blocked: string | null | undefined) {
  const onAdd = vi.fn();
  render(<InventoryActions active={2} blocked={blocked} onActivity={vi.fn()} onAdd={onAdd} />);
  const group = screen.getByRole('group', { name: 'Server inventory actions' });
  return { onAdd, group, add: within(group).getByRole('button', { name: 'Add server' }) };
}

describe('why a server cannot be added', () => {
  it('names each reason, and none while the providers are first read', () => {
    expect(addServerBlocked(null, false)).toBeUndefined();
    expect(addServerBlocked(null, true)).toBe(PROVIDERS_UNREAD);
    expect(addServerBlocked({ ...catalog, providers: [] }, false)).toMatch(/^No way to add/);
    expect(addServerBlocked({ ...catalog, secret_store_configured: false }, false)).toBe(
      NO_SECRET_STORE,
    );
    expect(addServerBlocked(catalog, false)).toBeNull();
  });

  it('does not trust providers read before the latest read failed', () => {
    expect(addServerBlocked(catalog, true)).toBe(PROVIDERS_UNREAD);
  });
});

describe("the inventory's actions", () => {
  it('make Add server the primary action while a server can be added', () => {
    const { onAdd, group, add } = actions(null);
    expect(within(group).getByRole('link', { name: 'Setup' })).toHaveClass('ui-button-secondary');
    expect(within(group).getByRole('button', { name: /^Activity/ })).toHaveTextContent('2 active');
    expect(add).toHaveClass('ui-button-primary');
    fireEvent.click(add);
    expect(onAdd).toHaveBeenCalledTimes(1);
  });

  it('keep an unavailable Add server in their own style, saying why, and doing nothing', () => {
    const { onAdd, group, add } = actions(NO_SECRET_STORE);
    for (const control of [within(group).getByRole('link', { name: 'Setup' }), add]) {
      expect(control).toHaveClass('ui-button-secondary');
    }
    expect(add).not.toHaveClass('ui-button-primary');
    expect(add).toHaveAttribute('aria-disabled', 'true');
    expect(add).toHaveAccessibleDescription(NO_SECRET_STORE);
    // Focusable, so the keyboard reaches the reason too.
    expect(add).toBeEnabled();
    fireEvent.click(add);
    expect(onAdd).not.toHaveBeenCalled();
  });

  it('let Add server wait, in their own style, while the providers are first read', () => {
    const { add } = actions(undefined);
    expect(add).toBeDisabled();
    expect(add).toHaveClass('ui-button-secondary');
  });
});
