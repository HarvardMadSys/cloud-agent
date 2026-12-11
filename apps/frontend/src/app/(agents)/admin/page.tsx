import { redirect } from 'next/navigation';

/**
 * Admin has no page of its own; the header's Admin link opens Users. Without
 * this, the bare address fell through to the task route and reported that no
 * agent job is named "admin".
 */
export default function AdminIndexPage() {
  redirect('/admin/users');
}
