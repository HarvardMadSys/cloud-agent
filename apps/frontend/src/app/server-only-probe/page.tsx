'use client';

// Written by scripts/check-server-only-guard.mjs for the duration of one
// build, then removed. A Client Component importing the server reader is the
// mistake this check exists to make impossible.
import { readRuntimeSiteConfig } from '@/config/site.server';

export default function Probe() {
  return <p>{typeof readRuntimeSiteConfig}</p>;
}
