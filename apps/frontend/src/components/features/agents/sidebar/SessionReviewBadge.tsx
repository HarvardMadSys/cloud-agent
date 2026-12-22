import { useT } from '@/components/providers';

export function SessionReviewBadge({
  shown,
  className = '',
}: {
  shown: boolean;
  className?: string;
}) {
  const t = useT();
  if (!shown) return null;
  const reason = t('sidebar.waitingForAnswer');
  return (
    <span
      role="status"
      aria-label={reason}
      title={reason}
      className={`font-medium text-amber-700 dark:text-amber-300 ${className}`}
    >
      {t('sidebar.needsReview')}
    </span>
  );
}
