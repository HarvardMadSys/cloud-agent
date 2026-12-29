import { useState } from 'react';
import { getGlobalEnvironment, testEnvironment } from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentRun } from '@/lib/api/environments';
import { APIError } from '@/lib/utils/errors';

const changedElsewhere = (cause: unknown): cause is APIError =>
  cause instanceof APIError && cause.code === 'environment_changed';

function worded(cause: unknown): never {
  if (changedElsewhere(cause)) cause.wording = 'environment.changedElsewhere';
  throw cause;
}

/**
 * Test the saved `environment` with the owner's global variables, and say which version of them it
 * used. They may have been saved in another tab since `globals` was read, which refuses the test:
 * it is then asked for once more with the current ones.
 */
export async function testCurrentVersion(
  environment: EnvironmentConfig,
  globals: EnvironmentConfig,
): Promise<{ run: EnvironmentRun; globals: EnvironmentConfig }> {
  const test = async (used: EnvironmentConfig) => ({
    run: await testEnvironment(environment.id!, environment.revision, used.revision).catch(worded),
    globals: used,
  });
  try {
    return await test(globals);
  } catch (cause) {
    if (!changedElsewhere(cause)) throw cause;
    const current = await getGlobalEnvironment();
    if (current.revision === globals.revision) throw cause;
    return test(current);
  }
}

/** The owner's global variables as given, or as a test read them since when that is newer. */
export function useNewestGlobals(given: EnvironmentConfig) {
  const [read, setRead] = useState(given);
  return [read.revision > given.revision ? read : given, setRead] as const;
}
