import '@/lib/i18n/dictionaries/nimbo';

/** What to say while the place is looked for, by who has to answer. */
export const ASKING = {
  reader: 'nimbo.weather.asking',
  browser: 'nimbo.weather.finding',
} as const;

export const PROBLEM = {
  refused: 'nimbo.weather.refused',
  notFound: 'nimbo.weather.notFound',
} as const;
