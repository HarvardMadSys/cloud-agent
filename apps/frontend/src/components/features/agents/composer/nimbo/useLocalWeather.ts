'use client';

import { useQuery } from '@tanstack/react-query';
import { readWeather, type WeatherApi } from '@/lib/api/weather';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { usePoll } from '@/lib/usePoll';
import type { NimboWeather } from './NimboWeather';
import { placeNow, useWeatherChoice, type WeatherChoice } from './weatherPlace';

/** As long as the service keeps an answer. */
export const WEATHER_EVERY_MS = 15 * 60_000;

export const weatherKey = (account?: string) => ['local-weather', account];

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
  /** Reads again where the last read had no weather. */
  lookAgain: () => void;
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
        // What the reader's choice is by now, here or in another tab: turned off, it stays off and
        // nothing is sent; a place another tab found first is kept, and only that one is sent.
        let kept = null as WeatherChoice;
        choose((current) => (kept = current === place ? now : current));
        if (!kept || kept === 'off') return null;
        const weather = await readWeather(kept, signal);
        return weather && asWorn(weather);
      },
    },
    appQueryClient,
  );
  usePoll(() => refetch(), shows ? WEATHER_EVERY_MS : null);
  // Without an answer now, an earlier one would be weather that may have passed.
  const weather = shows && !isError ? (data ?? null) : null;
  const reading = shows && isFetching;
  const lookAgain = () => {
    if (shows && !weather && !isFetching) void refetch();
  };
  return { choice, weather, reading, lookAgain };
}
