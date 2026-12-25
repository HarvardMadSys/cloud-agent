import type { ReactNode } from 'react';

/**
 * What stands in the middle of a page that has nothing else to show: it is missing, it could not be
 * read, or the visitor may not open it.
 *
 * An error boundary shows this when anything above it may have failed, so it uses no hook, context
 * or provider.
 */
export function ScreenMessage({
  as: Tag = 'div',
  fill = 'area',
  lang,
  figure,
  title,
  alert = false,
  actions,
  children,
}: {
  as?: 'div' | 'main';
  /** The page's area inside the app, or the whole window where there is no app around it. */
  fill?: 'area' | 'window';
  lang?: string;
  /** A drawing over the title. It is read, and reached with Tab, after the actions. */
  figure?: ReactNode;
  title: ReactNode;
  /** Announce the text at once. */
  alert?: boolean;
  /** Buttons or links under the text. */
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Tag
      lang={lang}
      className={`flex flex-col items-center justify-center gap-3 px-4 py-8 text-center ${
        fill === 'window' ? 'min-h-screen' : 'h-full flex-1'
      }`}
    >
      <h1 className="text-xl font-semibold text-foreground">{title}</h1>
      <p role={alert ? 'alert' : undefined} className="max-w-md text-sm text-secondary">
        {children}
      </p>
      {actions ? (
        <div className="flex flex-wrap items-center justify-center gap-3">{actions}</div>
      ) : null}
      {figure ? <div className="order-first">{figure}</div> : null}
    </Tag>
  );
}
