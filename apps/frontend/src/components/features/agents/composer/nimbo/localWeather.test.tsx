// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { onlineManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { agentConfig } from '@/test/connectionConfig';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { NimboOnBox } from './NimboOnBox';
import { WEATHER_EVERY_MS, weatherStorageKey } from './useLocalWeather';
// Loaded on first use: here before the first test, so that no wait includes it.
import './NimboMind';
import './play';
import './WeatherBubble';
import './WeatherDrawing';

vi.mock('../SubscriptionMode', () => ({ useModelNotice: () => false }));
const readWeather = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/weather', () => ({ readWeather }));

const KEY = weatherStorageKey('reader');
const RAIN = { sky: 'rain', heavy: true, is_day: true, temperature_c: 11.6, wind_kmh: 9 };
beforeEach(() => {
  readWeather.mockReset().mockResolvedValue(RAIN);
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  appQueryClient.clear();
});

function show({ enabled = true } = {}) {
  const taskBox = createRef<HTMLTextAreaElement>();
  render(
    <LocaleProvider>
      <textarea ref={taskBox} aria-label="Task" />
      <NimboOnBox
        account="reader"
        locked={false}
        noRepositories={false}
        config={agentConfig({ weather_enabled: enabled })}
        modes={{ mode: 'models' }}
        taskBox={taskBox}
        cheering={false}
      />
    </LocaleProvider>,
  );
}
const nimbo = () => screen.getByRole('button', { name: 'Play with Nimbo' });
const bubble = () => screen.queryByRole('group', { name: 'Nimbo' });
const settle = () => act(async () => void (await new Promise((done) => setTimeout(done, 50))));

it('wears the weather without a question, and tells it when poked', async () => {
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  expect(bubble()).toBeNull();
  expect(nimbo()).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(nimbo());
  expect(await screen.findByText('Heavy rain, 12 °C / 53 °F', { selector: 'p' })).toBeVisible();
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Heavy rain, 12 °C'));
  expect(nimbo()).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('link', { name: 'Weather data by Open-Meteo.com' })).toHaveAttribute(
    'href',
    'https://open-meteo.com/',
  );
  // The open bubble tells what Nimbo wears, and reads nothing of its own.
  expect(readWeather).toHaveBeenCalledTimes(1);
});

it('is itself where there is no weather to show', async () => {
  readWeather.mockResolvedValue(null);
  show();
  await waitFor(() => expect(readWeather).toHaveBeenCalled());
  fireEvent.click(nimbo());
  await settle();
  expect(bubble()).toBeNull();
  expect(nimbo()).not.toHaveAttribute('data-sky');
  expect(nimbo()).not.toHaveAttribute('aria-expanded');
});

it('reads nothing where the deployment has it off, or the reader does', async () => {
  show({ enabled: false });
  await settle();
  cleanup();
  // As written by the version that asked first and was told no.
  localStorage.setItem(KEY, 'off');
  show();
  fireEvent.click(nimbo());
  await settle();
  expect(bubble()).toBeNull();
  expect(readWeather).not.toHaveBeenCalled();
});

it('reads it again as often as the service has a new answer', async () => {
  vi.useFakeTimers();
  try {
    show();
    await act(async () => void (await vi.advanceTimersByTimeAsync(100)));
    expect(readWeather).toHaveBeenCalledTimes(1);
    await act(async () => void (await vi.advanceTimersByTimeAsync(WEATHER_EVERY_MS)));
    expect(readWeather).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

it('keeps no weather that may have passed when a read fails', async () => {
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  fireEvent.click(nimbo());
  expect(await screen.findByText(/Heavy rain/, { selector: 'p' })).toBeVisible();
  readWeather.mockRejectedValue(new Error('no answer'));
  await act(async () => {
    await appQueryClient.refetchQueries({ queryKey: ['local-weather'] });
  });
  await waitFor(() => expect(nimbo()).not.toHaveAttribute('data-sky'));
  expect(bubble()).toBeNull();

  // A poke reads it again, and Nimbo does not speak up by itself once it is back.
  readWeather.mockResolvedValue(RAIN);
  fireEvent.click(nimbo());
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  await settle();
  expect(bubble()).toBeNull();
});

it('closes its bubble on Escape, a press elsewhere and typing, and leaves the caret alone', async () => {
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  const task = screen.getByRole('textbox', { name: 'Task' });
  task.focus();
  for (const leave of [
    () => fireEvent.keyDown(window, { key: 'Escape' }),
    () => fireEvent.pointerDown(document.body),
    () => fireEvent.input(task, { target: { value: 'x' } }),
  ]) {
    fireEvent.click(nimbo());
    await waitFor(() => expect(bubble()).toBeVisible());
    expect(task).toHaveFocus();
    leave();
    expect(bubble()).toBeNull();
    expect(task).toHaveFocus();
  }
});

it('shows no weather from before while offline', async () => {
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  readWeather.mockRejectedValue(new TypeError('Failed to fetch'));
  onlineManager.setOnline(false);
  await act(async () => {
    void appQueryClient.refetchQueries({ queryKey: ['local-weather'] });
  });
  await waitFor(() => expect(nimbo()).not.toHaveAttribute('data-sky'));
  onlineManager.setOnline(true);
});

it('lets its own rain and rainbow hide the weather', async () => {
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  for (let poke = 0; poke < 5; poke += 1) fireEvent.click(nimbo());
  expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
  expect(nimbo()).not.toHaveAttribute('data-sky');
});
