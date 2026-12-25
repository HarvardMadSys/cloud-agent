// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { weatherStorageKey } from '@/components/features/agents/composer/nimbo/weatherPlace';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { NimboSettings } from './NimboSettings';

const deployment = vi.hoisted(() => ({ weather_enabled: true }));
vi.mock('@/components/features/agents/useAgentConfig', () => ({
  useAgentConfig: () => ({ data: deployment }),
}));
vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'reader' }));

const KEY = weatherStorageKey('reader');
const locate = vi.fn();

beforeEach(() => {
  deployment.weather_enabled = true;
  locate
    .mockReset()
    .mockImplementation((found: PositionCallback) =>
      found({ coords: { latitude: 51.5072, longitude: -0.1276 } } as GeolocationPosition),
    );
  vi.stubGlobal('isSecureContext', true);
  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: { watchPosition: locate, clearWatch: vi.fn() },
  });
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

const show = () =>
  render(
    <LocaleProvider>
      <NimboSettings />
    </LocaleProvider>,
  );
const weather = () => screen.getByRole('switch', { name: 'Local weather' });

it('turns the weather on with a rounded place, and off without keeping it', async () => {
  show();
  expect(weather()).not.toBeChecked();
  fireEvent.click(weather());
  await waitFor(() => expect(weather()).toBeChecked());
  expect(JSON.parse(localStorage.getItem(KEY)!)).toMatchObject({ latitude: 51.5, longitude: -0.1 });
  fireEvent.click(weather());
  expect(weather()).not.toBeChecked();
  expect(localStorage.getItem(KEY)).toBe('off');
});

/** Holds the browser's answer until it is called. */
function holdPlace(): () => void {
  let answer: PositionCallback = () => undefined;
  locate.mockImplementation((found: PositionCallback) => {
    answer = found;
  });
  return () => answer({ coords: { latitude: 1, longitude: 2 } } as GeolocationPosition);
}
const settle = () => act(async () => void (await new Promise((done) => setTimeout(done, 20))));

it('keeps a yes whose answer comes after the page was left', async () => {
  const answer = holdPlace();
  const { unmount } = show();
  fireEvent.click(weather());
  unmount();
  answer();
  await settle();
  expect(localStorage.getItem(KEY)).toContain('"latitude":1');
});

it('keeps a no that was said in another tab while the browser was asked', async () => {
  const answer = holdPlace();
  show();
  fireEvent.click(weather());
  localStorage.setItem(KEY, 'off');
  answer();
  await settle();
  expect(localStorage.getItem(KEY)).toBe('off');
  expect(weather()).not.toBeChecked();
});

it('says why it cannot, and is not there where the deployment has no weather', () => {
  vi.stubGlobal('isSecureContext', false);
  const { unmount } = show();
  expect(weather()).toBeDisabled();
  expect(screen.getByText('This browser cannot share your location.')).toBeVisible();
  unmount();
  deployment.weather_enabled = false;
  show();
  expect(screen.queryByRole('switch')).not.toBeInTheDocument();
});
