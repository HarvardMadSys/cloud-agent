import { notFound } from 'next/navigation';

/**
 * Every admin address that matches no page, such as a mistyped
 * `/admin/server`. Without this, Next showed the app's own "page not found"
 * outside the admin layout, with no admin sections to go on to; `notFound()`
 * here shows `admin/not-found.tsx` inside it.
 */
export default function AdminMissingPage() {
  notFound();
}
