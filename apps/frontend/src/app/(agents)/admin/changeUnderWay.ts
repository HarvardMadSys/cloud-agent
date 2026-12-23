// For tests: a change of an admin page that is sent now and answered when the test says.
import { deferred } from '@/test/deferred';
import { ADMIN_REQUEST_EVENT, type AdminRequest } from '@/lib/api/client';

/** Returns what ends the change. */
export function changeUnderWay(): () => void {
  const answer = deferred<Response>();
  const detail: AdminRequest = { answer: answer.promise, changes: true };
  window.dispatchEvent(new CustomEvent(ADMIN_REQUEST_EVENT, { detail }));
  return () => answer.resolve(Response.json({}));
}
