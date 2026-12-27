import type { ApiSchemas } from './generated';
import { getJson } from './request';

export type WeatherApi = ApiSchemas['Weather'];

/** The weather near the reader now, or null when there is none to show. */
export async function readWeather(signal?: AbortSignal): Promise<WeatherApi | null> {
  const { weather } = await getJson<ApiSchemas['WeatherResponse']>('/v1/agent/weather', signal);
  return weather;
}
