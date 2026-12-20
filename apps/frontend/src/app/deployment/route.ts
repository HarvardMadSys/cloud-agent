// The deployment this web server runs now: `{"version": "<commit>"}`, the
// version every page's footer shows, or '' when none is configured.
//
// A page keeps running the code it loaded until it is reloaded. It reads this
// when it is shown, focused or reconnected, and offers a reload when the answer
// differs from the version it was rendered with (`NewVersionNotice.tsx`). The
// value is read per request, never at build time, and is never cached.

import { readDeploymentVersion } from '@/config/site.server';

export async function GET(): Promise<Response> {
  return Response.json(
    { version: await readDeploymentVersion() },
    { headers: { 'Cache-Control': 'no-store' } },
  );
}
