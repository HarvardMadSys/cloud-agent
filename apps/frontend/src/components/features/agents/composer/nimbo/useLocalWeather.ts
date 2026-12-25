'use client';

import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { readWeather, type WeatherApi } from '@/lib/api/weather';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { usePoll } from '@/lib/usePoll';
import type { NimboWeather } from './NimboWeather';
import { locate, placeNow, useWeatherChoice, type WeatherChoice } from './weatherPlace';

/** As long as the service keeps an answer. */
export const WEATHER_EVERY_MS = 15 * 60_000;

const weatherKey = (account?: string) => ['local-weather', account];

const asWorn = (weather: WeatherApi): NimboWeather => ({
  sky: weather.sky,
  heavy: weather.heavy,
  isDay: weather.is_day,
  temperatureC: weather.temperature_c,
  windKmh: weather.wind_kmh,
});

/** The weather where the reader is, for one who chose it; null when there is none to show. */
export function useLocalWeather(
  account: string | undefined,
  available = true,
): {
  choice: WeatherChoice;
  weather: NimboWeather | null;
  reading: boolean;
} {
  const [choice, choose] = useWeatherChoice(account);
  const place = choice === 'off' ? null : choice;
  const shows = available && place !== null;
  const { data, isError, isFetching, refetch } = useQuery(
    {
      queryKey: weatherKey(account),
      enabled: shows,
      staleTime: WEATHER_EVERY_MS,
      // Offline a read fails at once, instead of waiting behind the last answer.
      networkMode: 'always',
      queryFn: async ({ signal }) => {
        const now = await placeNow(place!);
        // Turned off meanwhile, here or in another tab, it stays off and nothing is sent.
        let kept = false;
        choose((current) => {
          kept = current === place;
          return kept ? now : current;
        });
        if (!kept) return null;
        const weather = await readWeather(now, signal);
        return weather && asWorn(weather);
      },
    },
    appQueryClient,
  );
  usePoll(() => refetch(), shows ? WEATHER_EVERY_MS : null);
  // Without an answer now, an earlier one would be weather that may have passed.
  const weather = shows && !isError ? (data ?? null) : null;
  return { choice, weather, reading: shows && isFetching };
}

/** Turns the weather on, which asks the browser for the place, and off, which forgets it. */
export function useWeatherSwitch(account: string | undefined) {
  const [choice, choose] = useWeatherChoice(account);
  const [asking, setAsking] = useState(false);
  const [refused, setRefused] = useState(false);
  /** The latest ask of this view; turning the weather off ends it. */
  const asked = useRef(0);

  async function turnOn() {
    if (asking) return;
    const turn = (asked.current += 1);
    setAsking(true);
    setRefused(false);
    try {
      const place = await locate();
      // A yes counts even if its view has closed since, but not over a no said since anywhere.
      if (turn === asked.current) choose((current) => (current === choice ? place : current));
    } catch {
      if (turn === asked.current) setRefused(true);
    }
    if (turn === asked.current) setAsking(false);
  }

  function turnOff() {
    asked.current += 1;
    setAsking(false);
    setRefused(false);
    choose(() => 'off');
    appQueryClient.removeQueries({ queryKey: weatherKey(account) });
  }

  return { on: choice !== null && choice !== 'off', asking, refused, turnOn, turnOff };
}
