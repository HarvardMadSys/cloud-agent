import Link from 'next/link';

import { BackIcon, ForwardIcon } from '@/components/ui/icons';

/** From the page of one thing to that of the one before or after it. Greyed without `href`. */
export function StepLink({
  label,
  href,
  back = false,
  onClick,
}: {
  label: string;
  href: string | null;
  back?: boolean;
  onClick?: () => void;
}) {
  const Icon = back ? BackIcon : ForwardIcon;
  const icon = <Icon size={16} aria-hidden />;
  return href ? (
    <Link
      href={href}
      aria-label={label}
      title={label}
      onClick={onClick}
      className="ui-icon-button ui-button-ghost"
    >
      {icon}
    </Link>
  ) : (
    <span aria-hidden className="ui-icon-button pointer-events-none opacity-40">
      {icon}
    </span>
  );
}
