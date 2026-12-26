import { accountSetting } from '@/lib/storedSetting';

/** Where the reader is, to about 11 km: it is rounded before anything keeps or sends it. */
export interface Place {
  latitude: number;
  longitude: number;
  /** When the browser said so (epoch milliseconds). */
  at: number;
}

/** The place whose weather Nimbo shows, `off` once refused, null until the reader is asked. */
export type WeatherChoice = Place | 'off' | null;

const isNumber = (value: unknown, limit: number) =>
  typeof value === 'number' && Math.abs(value) <= limit;

function parse(saved: string | null): WeatherChoice {
  if (saved === 'off') return 'off';
  try {
    const { latitude, longitude, at } = JSON.parse(saved ?? '{}') ?? {};
    const valid = isNumber(latitude, 90) && isNumber(longitude, 180) && isNumber(at, Infinity);
    return valid ? { latitude, longitude, at } : null;
  } catch {
    return null;
  }
}

export const { storageKey: weatherStorageKey, useSetting: useWeatherChoice } =
  accountSetting<WeatherChoice>('agents.nimbo.weather.', parse, (choice) =>
    choice === 'off' ? choice : JSON.stringify(choice),
  );

/** Whether this browser can say where it is. */
export const canLocate = () => window.isSecureContext && 'geolocation' in navigator;

/** A place this old is asked for again, for a reader who travels. */
export const PLACE_FRESH_MS = 60 * 60_000;

/** `place`, or a newer one where the browser gives it without asking the reader. */
export async function placeNow(place: Place): Promise<Place> {
  if (Date.now() - place.at < PLACE_FRESH_MS || !canLocate()) return place;
  try {
    const { state } = await navigator.permissions.query({ name: 'geolocation' });
    if (state !== 'granted') return place;
    const { locate } = await import('./locate');
    return await locate();
  } catch {
    return place;
  }
}
