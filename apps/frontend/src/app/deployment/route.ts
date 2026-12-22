// The web server's current version. `NewVersionNotice.tsx` offers a reload when it differs from the
// version the open page was rendered with.
import { readDeploymentVersion } from '@/config/site.server';

export async function GET(): Promise<Response> {
  return Response.json(
    { version: await readDeploymentVersion() },
    { headers: { 'Cache-Control': 'no-store' } },
  );
}
