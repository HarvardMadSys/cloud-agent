// A Client Component that imports this module must fail the build, and this line is what makes it:
// importing `next/server` alone does not. `scripts/check-server-only-guard.mjs` proves it.
import 'server-only';

import { cache } from 'react';
import { connection } from 'next/server';

import { controlPlaneUrl, readPublic } from './controlPlane.server';
import {
  deploymentVersion,
  parseRuntimeSiteConfig,
  parseSavedAppearance,
  withDeployment,
  type PublicAppearance,
  type RuntimeSiteConfig,
} from './site';

// Only a failure fallback: every render still asks for fresh saved settings.
let lastKnownGood: { api: string; sequence: number; appearance: PublicAppearance } | null = null;
let readSequence = 0;

/**
 * The site identity for the request being rendered. `connection()` marks the render as
 * per-request: without it `next build` would bake the build machine's environment into every page.
 * `cache` shares one read between metadata and the root layout, and only within a request.
 */
export const readRuntimeSiteConfig = cache(async (): Promise<RuntimeSiteConfig> => {
  await connection();
  const api = controlPlaneUrl();
  // The browser tests run the app without a control-plane address.
  if (!api) return parseRuntimeSiteConfig(process.env);
  const sequence = ++readSequence;
  const appearance = await readPublic(`${api}/v1/agent/site-config`, parseSavedAppearance);
  // An older overlapping render must not replace a newer successful read.
  if (appearance && sequence > (lastKnownGood?.sequence ?? 0)) {
    lastKnownGood = { api, sequence, appearance };
  }
  const known = lastKnownGood?.api === api ? lastKnownGood.appearance : null;
  return withDeployment(appearance ?? known, process.env);
});

/** An open page compares it with the one that rendered it (`app/deployment/route.ts`). */
export async function readDeploymentVersion(): Promise<string> {
  await connection();
  return deploymentVersion(process.env);
}
