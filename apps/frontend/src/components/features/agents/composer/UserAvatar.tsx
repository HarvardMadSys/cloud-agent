'use client';

import { useAuth } from '@/components/providers';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import type { WorkInsights } from '@/lib/api/insights';

/** The avatar's place, with the placeholder until there is a picture. */
export function AvatarTile({
  imageDataUrl,
  companionDataUrl,
}: {
  imageDataUrl?: string | null;
  companionDataUrl?: string;
}) {
  return (
    // A companion is a light disc, so its tile is light in the dark theme too.
    <div className="h-12 w-12 shrink-0 overflow-hidden rounded-[14px] bg-surface-hover dark:bg-gray-100">
      <AvatarImage imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />
    </div>
  );
}

/** How the avatar is made is explained under My Settings → Profile (`AvatarGuide`). */
export function UserAvatar({ view }: { view: WorkInsights | null }) {
  const userId = useAuth().state.user?.id;
  const { profile, loading } = useUserProfile(userId);
  const imageDataUrl = profile?.image_data_url;
  const companionDataUrl = loading ? undefined : view?.avatar?.data_url;

  return <AvatarTile imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />;
}
