'use client';

import { useAuth } from '@/components/providers';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import type { WorkInsights } from '@/lib/api/insights';
import { useUserHomeProfile } from './useUserHomeProfile';

export function UserAvatar({ view }: { view?: WorkInsights | null }) {
  const { state } = useAuth();
  const userId = state.user?.id;
  if (view !== undefined)
    return <ProfileAvatar key={userId ?? 'signed-out'} userId={userId} view={view} />;
  return <AccountAvatar key={userId ?? 'signed-out'} userId={userId} />;
}

function AccountAvatar({ userId }: { userId?: string }) {
  const { view } = useUserHomeProfile(userId);
  return <ProfileAvatar userId={userId} view={view} />;
}

function ProfileAvatar({ userId, view }: { userId?: string; view: WorkInsights | null }) {
  const { profile, loading } = useUserProfile(userId);
  const imageDataUrl = profile?.image_data_url;
  const companionDataUrl = loading ? undefined : view?.avatar?.data_url;

  // 48px, over the heading: New task is for the task box, which has to sit
  // high on the first screen. How the avatar is made is explained under My
  // Settings → Profile (`AvatarGuide`).
  return (
    // The image in its tile, and nothing around it.
    <div className="h-12 w-12 shrink-0 overflow-hidden rounded-[14px] bg-surface-hover">
      <AvatarImage imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />
    </div>
  );
}
