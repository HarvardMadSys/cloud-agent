'use client';

import { useT } from '@/components/providers';
import { useSkeleton } from '@/lib/useSkeleton';
import { ArchiveFilters, ArchivePage } from './ArchivePage';
import { ARCHIVE_LOAD, ArchiveListSkeleton } from './ArchiveSkeleton';

const ignore = () => undefined;

/** Archived from the click on its link until its page is here, which carries the outline on. */
export function ArchiveOutline() {
  const t = useT();
  const { phase, carried } = useSkeleton(true, ARCHIVE_LOAD);
  return (
    <ArchivePage>
      {/* What is typed or chosen before the page is here would be lost. */}
      <div ref={(element) => element?.setAttribute('inert', '')}>
        <ArchiveFilters
          search=""
          state=""
          repo=""
          repos={[]}
          disabled={false}
          onSearch={ignore}
          onState={ignore}
          onRepo={ignore}
        />
      </div>
      <p role="status" className="sr-only">
        {t('archive.loading')}
      </p>
      <ArchiveListSkeleton phase={phase} carried={carried} />
    </ArchivePage>
  );
}
