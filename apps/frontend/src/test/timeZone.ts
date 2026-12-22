import { afterAll, beforeAll } from 'vitest';

/** Node reads `TZ` again each time it is set. */
export function inTimeZone(zone: string): void {
  const own = process.env.TZ;
  beforeAll(() => {
    process.env.TZ = zone;
  });
  afterAll(() => {
    if (own === undefined) delete process.env.TZ;
    else process.env.TZ = own;
  });
}
