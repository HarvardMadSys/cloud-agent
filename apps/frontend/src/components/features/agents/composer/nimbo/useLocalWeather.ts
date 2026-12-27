'use client';

import { useQuery } from '@tanstack/react-query';
import { readWeather, type WeatherApi } from '@/lib/api/weather';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { accountSetting } from '@/lib/storedSetting';
import { usePoll } from '@/lib/usePoll';
import type { NimboWeather } from './NimboWeather';

/** As long as the service keeps an answer. */
export const WEATHER_EVERY_MS = 15 * 60_000;

/** Whether Nimbo shows the weather: on until the account turns it off in this browser. */
export const { storageKey: weatherStorageKey, useSetting: useWeatherOn } = accountSetting<boolean>(
  'agents.nimbo.weather.',
  (saved) => saved !== 'off',
  (on) => (on ? 'on' : 'off'),
);

const asWorn = (weather: WeatherApi): NimboWeather => ({
  sky: weather.sky,
  heavy: weather.heavy,
  isDay: weather.is_day,
  temperatureC: weather.temperature_c,
  windKmh: weather.wind_kmh,
});

/** The weather near the reader, unless they turned it off; null when there is none to show. */
export function useLocalWeather(account: string | undefined, available = true) {
  const [on] = useWeatherOn(account);
  const shows = available && on;
  const { data, isError, isFetching, refetch } = useQuery(
    {
      queryKey: ['local-weather', account],
      enabled: shows,
      staleTime: WEATHER_EVERY_MS,
      // Offline a read fails at once, instead of waiting behind the last answer.
      networkMode: 'always',
      queryFn: async ({ signal }) => {
        const weather = await readWeather(signal);
        return weather && asWorn(weather);
      },
    },
    appQueryClient,
  );
  usePoll(() => refetch(), shows ? WEATHER_EVERY_MS : null);
  // Without an answer now, an earlier one would be weather that may have passed.
  const weather = shows && !isError ? (data ?? null) : null;
  /** Reads again where the last read had no weather. */
  const lookAgain = () => {
    if (shows && !weather && !isFetching) void refetch();
  };
  return { weather, lookAgain };
}
