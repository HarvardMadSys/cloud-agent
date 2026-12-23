'use client';

import { createContext, useContext, type ReactNode } from 'react';

const Locked = createContext(false);

/**
 * A form's fields, which take no edit while it is saved or until Edit. Each control reads
 * `useFieldsLocked` for its `disabled`: a disabled fieldset would also take the press from the (i)
 * beside a label.
 */
export function FieldsLocked({
  when,
  className,
  children,
}: {
  when: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Locked.Provider value={when}>
      <div className={className}>{children}</div>
    </Locked.Provider>
  );
}

export function useFieldsLocked(): boolean {
  return useContext(Locked);
}
