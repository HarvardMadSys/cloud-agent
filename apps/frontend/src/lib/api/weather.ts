import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson } from './request';

export type WeatherApi = ApiSchemas['Weather'];

/** The weather at a place now, or null when there is none to show. */
export async function readWeather(
  { latitude, longitude }: ApiSchemas['WeatherRequest'],
  signal?: AbortSignal,
): Promise<WeatherApi | null> {
  const { weather } = await requestJson<ApiSchemas['WeatherResponse']>(
    '/v1/agent/weather',
    // Nothing but the place, whatever else is kept with it.
    jsonRequest('POST', { latitude, longitude }, signal),
  );
  return weather;
}
