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
  const reason = t('conversation.state.review');
  return (
    <span
      role="status"
      aria-label={reason}
      title={reason}
      className={`font-medium text-status-warning ${className}`}
    >
      {t('sidebar.needsReview')}
    </span>
  );
}
