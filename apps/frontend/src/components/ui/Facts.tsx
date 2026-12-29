"use client";

import { createContext, useContext, type ReactNode } from "react";

const LISTS = {
  /** One under another, with a hairline between them. */
  rows: "",
  /** The same in a `Drawer`, with less room for the labels. */
  drawer: "",
  /** The same, two abreast on a wide screen. */
  columns: "grid grid-cols-1 gap-x-12 lg:grid-cols-2",
  /** Without hairlines, for a dialog or the details of a row. */
  plain:
    "grid grid-cols-[minmax(0,8rem)_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px] leading-5",
  /** The same in small print, for a narrow pane. */
  small: "grid grid-cols-[7rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-[12px]",
  /** One after another in a line that wraps. `flex-col` gives each a line of its own. */
  inline: "flex flex-wrap gap-x-4 gap-y-0.5",
  /** Side by side, each label over its value. */
  tiles: "grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-x-4 gap-y-2",
};
type FactsLook = keyof typeof LISTS;

const ROW =
  "flex items-baseline gap-x-6 border-b border-border/60 py-2.5 text-sm leading-5";

const INK = {
  default: "text-foreground",
  muted: "text-muted",
  warning: "text-status-warning",
  error: "text-status-error",
};

const Look = createContext<FactsLook>("rows");

/** Facts about one thing: a list of `Fact`, each a label and its value. */
export function Facts({
  label,
  look = "rows",
  className = "",
  children,
}: {
  /** The list's accessible name. */
  label?: string;
  look?: FactsLook;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Look.Provider value={look}>
      <dl
        aria-label={label}
        className={`${LISTS[look]} ${className}`.trim() || undefined}
      >
        {children}
      </dl>
    </Look.Provider>
  );
}

/** One fact: what it is, and its value. In a row, a long value wraps under its label. */
export function Fact({
  label,
  children,
  tone = "default",
  tip,
  figure = false,
  detail,
}: {
  label: ReactNode;
  children: ReactNode;
  tone?: keyof typeof INK;
  /** What the value counts, on hover over its label; over the whole fact in a line. */
  tip?: string;
  /** A row's value is a measured figure, set at the far end of its label's line. */
  figure?: boolean;
  /**
   * What the value covers or why it is missing: on hover, and read after a value that is text by a
   * screen reader.
   */
  detail?: string | null;
}) {
  const look = useContext(Look);
  const value = {
    title: detail ?? undefined,
    "aria-label":
      detail && typeof children === "string"
        ? `${children}. ${detail}`
        : undefined,
  };
  if (look === "plain" || look === "small") {
    return (
      <div className="contents">
        <dt title={tip} className="break-words text-secondary">
          {label}
        </dt>
        <dd
          {...value}
          className={`min-w-0 [overflow-wrap:anywhere] ${INK[tone]}`}
        >
          {children}
        </dd>
      </div>
    );
  }
  if (look === "inline") {
    return (
      <div
        title={tip}
        className="flex min-w-0 flex-wrap items-baseline gap-x-2"
      >
        <dt className="break-words text-secondary">{label}</dt>
        <dd
          {...value}
          className={`min-w-0 [overflow-wrap:anywhere] ${INK[tone]}`}
        >
          {children}
        </dd>
      </div>
    );
  }
  if (look === "tiles") {
    return (
      <div className="min-w-0">
        <dt title={tip} className="text-xs text-secondary">
          {label}
        </dt>
        <dd {...value} className={`mt-0.5 break-words text-sm ${INK[tone]}`}>
          {children}
        </dd>
      </div>
    );
  }
  const [names, values] =
    look === "drawer"
      ? ["w-32", "basis-40 [overflow-wrap:anywhere]"]
      : ["w-40", "basis-48 break-words"];
  return (
    <div
      className={
        figure ? `${ROW} justify-between` : `${ROW} flex-wrap gap-y-0.5`
      }
    >
      <dt
        title={tip}
        className={`text-secondary ${figure ? "min-w-0" : `${names} shrink-0`}`}
      >
        {label}
      </dt>
      <dd
        {...value}
        className={`${INK[tone]} ${
          figure
            ? "shrink-0 text-right tabular-nums"
            : `min-w-0 flex-1 ${values}`
        }`}
      >
        {children}
      </dd>
    </div>
  );
}
