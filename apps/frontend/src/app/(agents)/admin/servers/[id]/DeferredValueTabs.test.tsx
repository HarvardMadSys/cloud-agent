// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import type { ServerTab } from '../../serverName';
import { DeferredValueTabs } from './DeferredValueTabs';
import type { ValueTabsProps } from './ValueTabs';

const Settings = () => <p>The settings</p>;
const download = vi.hoisted(() => ({ fails: true }));
vi.mock('./ValueTabs', () => ({
  get ValueTabs() {
    if (download.fails) throw new Error('offline');
    return Settings;
  },
}));

const tabs = (tab: ServerTab) => <DeferredValueTabs {...({ tab } as ValueTabsProps)} />;

afterEach(cleanup);

it('says on its own tabs alone that it could not be downloaded, and is asked for again', async () => {
  const { rerender } = render(tabs('settings'));
  expect(screen.getByText('Loading settings…')).toBeInTheDocument();
  expect(await screen.findByRole('button', { name: 'Retry' })).toBeVisible();
  rerender(tabs('history'));
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
  rerender(tabs('lease'));
  download.fails = false;
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('The settings')).toBeVisible();
});
