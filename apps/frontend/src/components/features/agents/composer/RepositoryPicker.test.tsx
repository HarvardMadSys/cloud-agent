// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RepositoryPicker } from './RepositoryPicker';
import './RepositoryPanel';

vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return { useT: () => (key: Parameters<typeof translate>[1]) => translate('en', key) };
});

afterEach(cleanup);

async function renderPicker(overrides: Partial<Parameters<typeof RepositoryPicker>[0]> = {}) {
  const onChange = vi.fn();
  const onOpenChange = vi.fn();
  const onRefresh = vi.fn();
  const onConfigure = vi.fn();
  render(
    <RepositoryPicker
      repos={['zeta/repo', 'alpha/one', 'alpha/one']}
      value=""
      onChange={onChange}
      open
      onOpenChange={onOpenChange}
      onRefresh={onRefresh}
      refreshing={false}
      onConfigure={onConfigure}
      onCreate={vi.fn()}
      createDisabled={false}
      disconnected={false}
      {...overrides}
    />,
  );
  await screen.findByRole('dialog', { name: 'Project' });
  return { onChange, onOpenChange, onRefresh, onConfigure };
}

describe('RepositoryPicker', () => {
  it('sorts and deduplicates repositories, searches, and keeps its footer actions', async () => {
    const { onChange, onRefresh, onConfigure } = await renderPicker();
    const panel = screen.getByRole('dialog', { name: 'Project' });
    const options = [...panel.querySelectorAll('[data-repository-option]')].map((row) =>
      row.getAttribute('aria-label'),
    );
    expect(options).toEqual(['Scratch', 'alpha/one', 'zeta/repo']);

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search repositories…' }), {
      target: { value: 'ZETA' },
    });
    expect(panel.querySelectorAll('[data-repository-option]')).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'zeta/repo' })).toBeInTheDocument();

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search repositories…' }), {
      target: { value: 'missing' },
    });
    expect(panel.querySelectorAll('[data-repository-option]')).toHaveLength(0);
    expect(onChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: /Configure repository access/ }));
    expect(onConfigure).toHaveBeenCalledTimes(1);
  });

  it('says its GitHub link leaves for GitHub, in a new tab', async () => {
    await renderPicker({ onCreate: vi.fn() });
    expect(screen.getByRole('button', { name: 'Create repository' })).toBeInTheDocument();
    const github = screen.getByRole('link', { name: 'Create on GitHub (opens in a new tab)' });
    expect(github).toHaveAttribute('href', 'https://github.com/new');
    expect(github).toHaveAttribute('target', '_blank');
    expect(within(github).getByText('↗')).toHaveAttribute('aria-hidden', 'true');
  });

  it('keeps Enter in the search as the first match and Escape with the trigger', async () => {
    const { onChange, onOpenChange } = await renderPicker();
    const search = screen.getByRole('searchbox', { name: 'Search repositories…' });
    fireEvent.change(search, { target: { value: 'alpha' } });
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledWith('alpha/one');
    expect(onOpenChange).toHaveBeenCalledWith(false);

    fireEvent.keyDown(screen.getByRole('dialog', { name: 'Project' }), { key: 'Escape' });
    expect(onOpenChange).toHaveBeenLastCalledWith(false);
  });

  it.each([{ isComposing: true }, { keyCode: 229 }])(
    'leaves an Enter that commits an input method’s word alone (%o)',
    async (composing) => {
      const { onChange } = await renderPicker();
      const search = screen.getByRole('searchbox', { name: 'Search repositories…' });
      expect(fireEvent.keyDown(search, { key: 'Enter', ...composing })).toBe(true);
      expect(onChange).not.toHaveBeenCalled();
    },
  );

  it('offers the temporary workspace and connects when GitHub is disconnected', async () => {
    const onConnect = vi.fn();
    await renderPicker({
      disconnected: true,
      onConnect,
      onRefresh: undefined,
      onConfigure: undefined,
    });
    expect(screen.getByRole('button', { name: 'Scratch' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Connect GitHub to use a repository' }));
    expect(onConnect).toHaveBeenCalledTimes(1);
  });
});
