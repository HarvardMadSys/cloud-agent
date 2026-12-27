// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { talksStorageKey } from '@/components/features/agents/composer/nimbo/useNimboTalks';
import { weatherStorageKey } from '@/components/features/agents/composer/nimbo/useLocalWeather';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { NimboSettings } from './NimboSettings';

const deployment = vi.hoisted(() => ({ weather_enabled: true }));
vi.mock('@/components/features/agents/useAgentConfig', () => ({
  useAgentConfig: () => ({ data: deployment }),
}));
vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'reader' }));

const KEY = weatherStorageKey('reader');

beforeEach(() => {
  deployment.weather_enabled = true;
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

const show = () =>
  render(
    <LocaleProvider>
      <NimboSettings />
    </LocaleProvider>,
  );
const weather = () => screen.getByRole('switch', { name: 'Local weather' });

it('has the weather on until it is turned off, and keeps that', () => {
  const { unmount } = show();
  expect(weather()).toBeChecked();
  fireEvent.click(weather());
  expect(weather()).not.toBeChecked();
  expect(localStorage.getItem(KEY)).toBe('off');
  unmount();
  show();
  expect(weather()).not.toBeChecked();
  fireEvent.click(weather());
  expect(weather()).toBeChecked();
});

it('has no weather to turn off where the deployment has none', () => {
  deployment.weather_enabled = false;
  show();
  expect(screen.queryByRole('switch', { name: 'Local weather' })).not.toBeInTheDocument();
});

it('lets the account stop Nimbo talking, with or without weather in the deployment', () => {
  deployment.weather_enabled = false;
  show();
  const talks = screen.getByRole('switch', { name: 'Nimbo talks' });
  expect(talks).toBeChecked();
  fireEvent.click(talks);
  expect(talks).not.toBeChecked();
  expect(localStorage.getItem(talksStorageKey('reader'))).toBe('0');
  fireEvent.click(talks);
  expect(localStorage.getItem(talksStorageKey('reader'))).toBe('1');
});
