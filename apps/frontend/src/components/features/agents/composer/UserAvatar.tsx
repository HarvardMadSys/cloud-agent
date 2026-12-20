'use client';

import { useAuth } from '@/components/providers';
import { AvatarImage, PokeBall } from '@/components/features/profile/AvatarImage';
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
  const companion = !imageDataUrl;

  // 56px, beside the heading: New task is for the task box, which has to sit
  // high on the first screen. How the avatar is made is explained under My
  // Settings → Profile (`AvatarGuide`).
  return (
    <div className="ui-avatar-glow relative isolate h-14 w-14 shrink-0">
      <span
        aria-hidden="true"
        className="absolute inset-0 -rotate-6 rounded-2xl border border-accent/20 bg-accent/5"
      />
      <div className="absolute inset-0.5 overflow-hidden rounded-[14px] border border-border bg-surface shadow-sm">
        <AvatarImage imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />
      </div>
      {companion && companionDataUrl ? (
        <span
          aria-hidden="true"
          className="absolute -bottom-1 -right-1 flex h-5 w-5 items-center justify-center rounded-full border border-border bg-surface shadow-sm"
        >
          <PokeBall className="h-3.5 w-3.5" />
        </span>
      ) : null}
    </div>
  );
}
