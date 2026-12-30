'use client';

import { createContext, useContext, type ReactNode } from 'react';

import type { SettingField } from '@/components/features/admin/values/types';

export interface RowHistory {
  open: (field: SettingField) => void;
  lastChange: (field: SettingField) => ReactNode;
}

export const RowHistoryContext = createContext<RowHistory | undefined>(undefined);

/** For a row: its history, and when it was changed last. The first setup has neither. */
export const useRowHistory = () => useContext(RowHistoryContext);
