'use client';

import type { ComponentProps, ReactNode } from 'react';
import { useAuth } from '@/components/providers';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import type { WorkInsights } from '@/lib/api/insights';
import type { UserProfile } from '@/lib/api/userProfile';
import { onDemand } from '@/lib/onDemand';
import { AvatarTile, COMPANION_LINE } from './AvatarTile';

type ChoiceProps = ComponentProps<typeof import('./CompanionButton').CompanionButton>;

/** The picture is there at once, and can be pressed when this has come. */
const Choice = onDemand<ChoiceProps>(
  () => import('./CompanionButton').then((module) => module.CompanionButton),
  ({ tile, firstVisit }) => (firstVisit ? <OverItsLine tile={tile} /> : tile),
);

/** The picture before its line has come, whose room is kept: the task box would jump. */
function OverItsLine({ tile }: { tile: ReactNode }) {
  return (
    <div className="flex flex-col items-center">
      {tile}
      <span aria-hidden="true" className={COMPANION_LINE}>
        &nbsp;
      </span>
    </div>
  );
}

/**
 * The companion in the habitat of the owner's work. One picked before or since that was drawn, or
 * whose habitat could not be read, stands in its plain habitat.
 */
function companionPicture(
  profile: UserProfile | null,
  view: WorkInsights | null,
  failed: boolean,
): string | undefined {
  const drawn = view?.avatar;
  const isPlain = (owner: UserProfile) =>
    drawn ? drawn.species !== owner.companion : failed || owner.companion_chosen;
  if (profile && isPlain(profile)) {
    return profile.companion_data_url;
  }
  return drawn?.data_url;
}

/**
 * The owner's photo, or their companion, which opens the others to choose from
 * (`CompanionButton`). How the avatar is made is explained under My Settings → Profile
 * (`AvatarGuide`).
 */
export function UserAvatar({
  view,
  failed = false,
  firstVisit = false,
}: {
  view: WorkInsights | null;
  /** The work insights, and so the habitat, could not be read. */
  failed?: boolean;
  firstVisit?: boolean;
}) {
  const userId = useAuth().state.user?.id;
  const { profile, loading } = useUserProfile(userId);
  const imageDataUrl = profile?.image_data_url;
  if (imageDataUrl) return <AvatarTile imageDataUrl={imageDataUrl} />;

  const tile = (
    <AvatarTile companionDataUrl={loading ? undefined : companionPicture(profile, view, failed)} />
  );
  if (!userId || !profile) return firstVisit ? <OverItsLine tile={tile} /> : tile;
  return <Choice userId={userId} profile={profile} firstVisit={firstVisit} tile={tile} />;
}
