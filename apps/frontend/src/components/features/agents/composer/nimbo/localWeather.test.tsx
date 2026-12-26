// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { onlineManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { agentConfig } from '@/test/connectionConfig';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { NimboOnBox } from './NimboOnBox';
import { ASK_MS, FIND_MS } from './locate';
import { PLACE_FRESH_MS, weatherStorageKey } from './weatherPlace';

vi.mock('../SubscriptionMode', () => ({ useModelNotice: () => false }));
const readWeather = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/weather', () => ({ readWeather }));

const KEY = weatherStorageKey('reader');
const RAIN = { sky: 'rain', heavy: true, is_day: true, temperature_c: 11.6, wind_kmh: 9 };
const locate = vi.fn();
const clearWatch = vi.fn();
let permission: PermissionState;
let asked: { state: PermissionState; onchange?: () => void };

function answers(latitude: number, longitude: number) {
  locate.mockImplementation((found: PositionCallback) =>
    found({ coords: { latitude, longitude } } as GeolocationPosition),
  );
}

beforeEach(() => {
  permission = 'prompt';
  readWeather.mockReset().mockResolvedValue(RAIN);
  locate.mockReset();
  answers(42.3736, -71.1097);
  vi.stubGlobal('isSecureContext', true);
  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: { watchPosition: locate, clearWatch },
  });
  Object.defineProperty(navigator, 'permissions', {
    configurable: true,
    value: { query: async () => (asked = { state: permission }) },
  });
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  appQueryClient.clear();
  vi.unstubAllGlobals();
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

it('asks for no place until the reader wants the weather', async () => {
  show();
  fireEvent.click(nimbo());
  expect(await screen.findByText('Shall I show your local weather?')).toBeVisible();
  expect(locate).not.toHaveBeenCalled();
  expect(readWeather).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Show it' }));
  expect(await screen.findByText('Heavy rain, 12 °C / 53 °F')).toBeVisible();
  expect(nimbo()).toHaveAttribute('data-sky', 'rain');
  expect(screen.getByRole('link', { name: 'Weather data by Open-Meteo.com' })).toHaveAttribute(
    'href',
    'https://open-meteo.com/',
  );
  // Rounded before it is kept or sent.
  expect(readWeather.mock.calls[0][0]).toMatchObject({ latitude: 42.4, longitude: -71.1 });
  expect(localStorage.getItem(KEY)).not.toMatch(/42\.37|71\.10/);
});

it('takes no for an answer, and does not ask again', async () => {
  show();
  fireEvent.click(nimbo());
  fireEvent.click(await screen.findByRole('button', { name: 'No thanks' }));
  expect(bubble()).toBeNull();
  expect(nimbo()).toHaveFocus();
  fireEvent.click(nimbo());
  await settle();
  expect(bubble()).toBeNull();
  expect(localStorage.getItem(KEY)).toBe('off');
  expect(locate).not.toHaveBeenCalled();
});

it('says so when the browser refuses, and may be asked again', async () => {
  locate.mockImplementation((_found, failed: PositionErrorCallback) =>
    failed({ code: 1 } as GeolocationPositionError),
  );
  show();
  fireEvent.click(nimbo());
  fireEvent.click(await screen.findByRole('button', { name: 'Show it' }));
  expect(await screen.findByText(/did not share your location/)).toBeVisible();
  expect(localStorage.getItem(KEY)).toBeNull();
  answers(1, 2);
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
});

describe('while the browser looks for the place', () => {
  const failsWith = (code: number) => (_found: PositionCallback, failed: PositionErrorCallback) =>
    failed({ code } as GeolocationPositionError);
  const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

  async function sayYes() {
    show();
    fireEvent.click(nimbo());
    const yes = await screen.findByRole('button', { name: 'Show it' });
    vi.useFakeTimers();
    fireEvent.click(yes);
    await pass(0);
  }
  afterEach(() => vi.useRealTimers());

  it('says that it looks, gives up in time, and may be asked again', async () => {
    permission = 'granted';
    locate.mockImplementation(() => 7);
    await sayYes();
    expect(screen.getByText(/Finding where you are/)).toBeVisible();
    await pass(FIND_MS - 1);
    expect(screen.getByText(/Finding where you are/)).toBeVisible();
    await pass(1);
    expect(screen.getByText(/could not find where you are/)).toBeVisible();
    expect(screen.queryByText(/did not share/)).not.toBeInTheDocument();
    expect(clearWatch).toHaveBeenCalledWith(7);

    answers(1, 2);
    vi.useRealTimers();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  });

  it('goes on after a failure that passes', async () => {
    let found: PositionCallback = () => undefined;
    locate.mockImplementation((ok: PositionCallback, failed: PositionErrorCallback) => {
      found = ok;
      failsWith(2)(ok, failed);
    });
    await sayYes();
    expect(screen.getByText(/Finding where you are/)).toBeVisible();
    await act(async () => found({ coords: { latitude: 1, longitude: 2 } } as GeolocationPosition));
    await pass(100);
    vi.useRealTimers();
    await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  });

  it('looks once the reader has allowed it', async () => {
    locate.mockImplementation(() => 7);
    await sayYes();
    expect(screen.getByText(/Waiting for your browser/)).toBeVisible();
    await pass(FIND_MS * 2);
    expect(screen.getByText(/Waiting for your browser/)).toBeVisible();
    asked.state = 'granted';
    await act(async () => asked.onchange?.());
    expect(screen.getByText(/Finding where you are/)).toBeVisible();
    await pass(FIND_MS);
    expect(screen.getByText(/could not find where you are/)).toBeVisible();
  });

  it('gives the reader time to answer, but not forever', async () => {
    locate.mockImplementation(() => 7);
    await sayYes();
    await pass(ASK_MS - 1);
    expect(screen.getByText(/Waiting for your browser/)).toBeVisible();
    await pass(1);
    expect(screen.getByText(/did not share your location/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await pass(0);
    expect(screen.getByRole('button', { name: 'Try again' })).toHaveAttribute('aria-busy', 'true');
  });

  it('stops looking when the reader says no after all', async () => {
    locate.mockImplementation(() => 7);
    await sayYes();
    clearWatch.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'No thanks' }));
    expect(clearWatch).toHaveBeenCalledWith(7);
    expect(localStorage.getItem(KEY)).toBe('off');
  });
});

it('looks again when poked without weather', async () => {
  keep(0);
  readWeather.mockResolvedValue(null);
  show();
  await waitFor(() => expect(readWeather).toHaveBeenCalledTimes(1));
  await settle();
  readWeather.mockResolvedValue(RAIN);
  fireEvent.click(nimbo());
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
});

it('has nothing to say where the deployment or the browser cannot', async () => {
  show({ enabled: false });
  fireEvent.click(nimbo());
  await settle();
  expect(bubble()).toBeNull();
  cleanup();
  vi.stubGlobal('isSecureContext', false);
  show();
  fireEvent.click(nimbo());
  await settle();
  expect(bubble()).toBeNull();
});

const keep = (age: number) =>
  localStorage.setItem(KEY, JSON.stringify({ latitude: 10, longitude: 20, at: Date.now() - age }));

it('asks for a newer place only where the browser needs not ask the reader', async () => {
  keep(PLACE_FRESH_MS * 2);
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  expect(locate).not.toHaveBeenCalled();
  expect(readWeather.mock.calls[0][0]).toMatchObject({ latitude: 10, longitude: 20 });
  cleanup();
  appQueryClient.clear();

  permission = 'granted';
  show();
  await waitFor(() =>
    expect(readWeather.mock.lastCall?.[0]).toMatchObject({ latitude: 42.4, longitude: -71.1 }),
  );
  await waitFor(() => expect(localStorage.getItem(KEY)).toContain('42.4'));
});

it('keeps no weather that may have passed when a read fails', async () => {
  keep(0);
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  readWeather.mockRejectedValue(new Error('no answer'));
  await act(async () => {
    await appQueryClient.refetchQueries({ queryKey: ['local-weather'] });
  });
  await waitFor(() => expect(nimbo()).not.toHaveAttribute('data-sky'));
  fireEvent.click(nimbo());
  expect(await screen.findByText('I can’t see the weather right now.')).toBeVisible();
});

it('closes its bubble on Escape, a press elsewhere and typing, and leaves the caret alone', async () => {
  keep(0);
  show();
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
  keep(0);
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

/** Holds the browser's answer until it is called. */
function holdPlace(): () => void {
  let answer: PositionCallback = () => undefined;
  locate.mockImplementation((found: PositionCallback) => {
    answer = found;
  });
  return () => answer({ coords: { latitude: 1, longitude: 2 } } as GeolocationPosition);
}

it('keeps a yes when the reader goes on to write before the browser answers', async () => {
  const answer = holdPlace();
  show();
  fireEvent.click(nimbo());
  fireEvent.click(await screen.findByRole('button', { name: 'Show it' }));
  fireEvent.input(screen.getByRole('textbox', { name: 'Task' }), { target: { value: 'fix' } });
  expect(bubble()).toBeNull();
  answer();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
});

describe('while a newer place is found', () => {
  /** Shows Nimbo for a place an hour old, and returns what lets the browser answer. */
  async function finding() {
    permission = 'granted';
    keep(PLACE_FRESH_MS * 2);
    const answer = holdPlace();
    show();
    await waitFor(() => expect(locate).toHaveBeenCalled());
    return answer;
  }

  it('stays off once turned off, and sends no place', async () => {
    const answer = await finding();
    localStorage.setItem(KEY, 'off');
    await act(async () => answer());
    await settle();
    expect(localStorage.getItem(KEY)).toBe('off');
    expect(readWeather).not.toHaveBeenCalled();
  });

  it('shows the weather of a place another tab found first, and sends no other', async () => {
    const answer = await finding();
    const theirs = { latitude: 5, longitude: 6, at: Date.now() };
    localStorage.setItem(KEY, JSON.stringify(theirs));
    await act(async () => answer());
    await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
    expect(localStorage.getItem(KEY)).toBe(JSON.stringify(theirs));
    expect(readWeather).toHaveBeenCalledTimes(1);
    expect(readWeather.mock.calls[0][0]).toEqual(theirs);
  });
});

it('stays in what Nimbo says when the question gives way to the weather', async () => {
  show();
  expect(nimbo()).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(nimbo());
  const yes = await screen.findByRole('button', { name: 'Show it' });
  expect(nimbo()).toHaveAttribute('aria-expanded', 'true');
  yes.focus();
  fireEvent.click(yes);
  expect(await screen.findByText('Heavy rain, 12 °C / 53 °F')).toBeVisible();
  expect(bubble()).toHaveFocus();
  // The open bubble tells what Nimbo wears, and reads nothing of its own.
  expect(readWeather).toHaveBeenCalledTimes(1);
});

it('lets its own rain and rainbow hide the weather', async () => {
  keep(0);
  show();
  await waitFor(() => expect(nimbo()).toHaveAttribute('data-sky', 'rain'));
  for (let poke = 0; poke < 5; poke += 1) fireEvent.click(nimbo());
  expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
  expect(nimbo()).not.toHaveAttribute('data-sky');
});

it.each(['', 'null', '[]', '{"latitude":"a"}', '{"latitude":91,"longitude":0,"at":1}'])(
  'reads %j in the store as no choice',
  async (saved) => {
    localStorage.setItem(KEY, saved);
    show();
    fireEvent.click(nimbo());
    expect(await screen.findByRole('button', { name: 'Show it' })).toBeVisible();
    expect(readWeather).not.toHaveBeenCalled();
  },
);
