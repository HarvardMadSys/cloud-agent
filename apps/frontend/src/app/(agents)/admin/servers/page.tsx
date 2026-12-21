import { redirect } from 'next/navigation';

/**
 * The Servers section is at `/admin/hosts`, its address from before it was
 * named Servers, which existing links use. An administrator who types the
 * section's name lands on it.
 */
export default function AdminServersPage() {
  redirect('/admin/hosts');
}
