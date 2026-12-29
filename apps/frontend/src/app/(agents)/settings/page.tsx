import { redirect } from 'next/navigation';
import { SETTINGS_PATHS } from '@/lib/navigation';

export default function SettingsIndexPage() {
  redirect(SETTINGS_PATHS.profile);
}
