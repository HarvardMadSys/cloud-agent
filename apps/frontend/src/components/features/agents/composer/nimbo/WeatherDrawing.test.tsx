import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { bearing, type NimboWeather, type Sky } from './NimboWeather';
import { Footwear, Headwear, WeatherBehind, WeatherInFront } from './WeatherDrawing';

const worn = (weather: Partial<NimboWeather>): NimboWeather => ({
  sky: 'clear',
  heavy: false,
  isDay: true,
  temperatureC: 15,
  windKmh: 5,
  ...weather,
});

const drawn = (weather: Partial<NimboWeather>) =>
  [WeatherBehind, Footwear, Headwear, WeatherInFront]
    .map((Part) => renderToStaticMarkup(<Part weather={worn(weather)} />))
    .join('');

const PARTS = [
  'rays',
  'stars',
  'friend',
  'fog',
  'rain',
  'bolt',
  'snow',
  'snowcap',
  'shades',
  'wind',
] as const;

const partsOf = (html: string) => PARTS.filter((part) => html.includes(`"ui-nimbo-${part}"`));

it.each<[Sky, Partial<NimboWeather>, readonly string[]]>([
  ['clear', {}, ['rays']],
  ['clear', { isDay: false }, ['stars']],
  ['clear', { temperatureC: 31 }, ['rays', 'shades']],
  // No sunglasses for a hot night, or under a grey sky.
  ['clear', { temperatureC: 31, isDay: false }, ['stars']],
  ['cloudy', { temperatureC: 31 }, ['friend']],
  ['partly_cloudy', {}, ['rays', 'friend']],
  ['fog', {}, ['fog']],
  ['drizzle', {}, ['rain']],
  ['rain', {}, ['rain']],
  ['thunder', {}, ['rain', 'bolt']],
  ['snow', { temperatureC: -3 }, ['snow', 'snowcap']],
  ['cloudy', { windKmh: 45 }, ['friend', 'wind']],
])('%s with %j is drawn with %j', (sky, more, parts) => {
  expect(partsOf(drawn({ sky, ...more }))).toEqual(parts);
});

it('has more fall in a heavy rain or snow, and shivers in the frost', () => {
  for (const sky of ['rain', 'snow'] as const) {
    expect(drawn({ sky, heavy: true }).length).toBeGreaterThan(drawn({ sky }).length);
  }
  expect(bearing(worn({ temperatureC: 0 }))).toEqual({ 'data-freezing': '' });
  expect(bearing(worn({ temperatureC: 1, windKmh: 30 }))).toEqual({ 'data-windy': '' });
});
