import { redirect } from 'next/navigation';

/** The section's address is `/admin/hosts`; this is for an administrator who types its name. */
export default function AdminServersPage() {
  redirect('/admin/hosts');
}
