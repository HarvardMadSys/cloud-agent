export type Sky =
  | 'clear'
  | 'partly_cloudy'
  | 'cloudy'
  | 'fog'
  | 'drizzle'
  | 'rain'
  | 'snow'
  | 'thunder';

/** The weather outside the reader's window, as Nimbo wears it. */
export interface NimboWeather {
  sky: Sky;
  heavy: boolean;
  isDay: boolean;
  temperatureC: number;
  windKmh: number;
}

export const isWindy = ({ windKmh }: NimboWeather) => windKmh >= 30;
export const isFreezing = ({ temperatureC }: NimboWeather) => temperatureC <= 0;

/** How it holds itself: it leans into a wind and shivers in the cold. */
export const bearing = (weather: NimboWeather) => ({
  'data-windy': isWindy(weather) ? '' : undefined,
  'data-freezing': isFreezing(weather) ? '' : undefined,
});
