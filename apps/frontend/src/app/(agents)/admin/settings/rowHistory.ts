'use client';

import { createContext, useContext, type ReactNode } from 'react';

import type { SettingField } from '@/components/features/admin/values/types';
import type { SettingPlace } from '@/lib/api/admin';

export interface RowHistory {
  open: (field: SettingField) => void;
  lastChange: (field: SettingField) => ReactNode;
}

export const RowHistoryContext = createContext<RowHistory | undefined>(undefined);

/** What the records of a setting are asked for by. */
export const placeOf = ({ document, host, allocation, key }: SettingField): SettingPlace => ({
  document,
  key,
  ...(host ? { host } : {}),
  ...(allocation ? { allocation_id: allocation } : {}),
});

/** For a row: its history, and when it was changed last. The first setup has neither. */
export const useRowHistory = () => useContext(RowHistoryContext);
