'use client';

import { AvatarImage } from '@/components/features/profile/AvatarImage';

/** The line under the avatar on a first visit, which names the companion or offers the choice. */
export const COMPANION_LINE =
  '-mb-2.5 mt-1 px-2 text-[13px] font-medium leading-4 [@media(min-height:800px)]:mb-0 [@media(min-height:800px)]:mt-1.5 [@media(min-height:800px)]:leading-5';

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
