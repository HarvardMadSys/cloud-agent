import { notFound } from 'next/navigation';

/**
 * The page header's notices and the tab's title. A page shown before admin access is confirmed
 * cannot read the settings or the queue, so it turns both notices off; Settings lists missing
 * settings itself.
 */
export default function AdminMissingPage() {
  notFound();
}
