import { afterAll, beforeAll } from 'vitest';

/**
 * Run the tests of this file as a browser in time zone `zone` would show
 * local times, whatever the machine's own zone is, and restore it afterwards.
 * Node reads `TZ` again each time it is set.
 */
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
