'use client';

import { AvatarImage } from '@/components/features/profile/AvatarImage';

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
    <div className="ui-new-task-avatar shrink-0 overflow-hidden bg-surface-hover dark:bg-tile">
      <AvatarImage imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />
    </div>
  );
}
