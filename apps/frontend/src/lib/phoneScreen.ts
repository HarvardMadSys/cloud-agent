import { PHONE_QUERY } from './phoneQuery';
import { useMediaQuery } from './useMediaQuery';

export const usePhone = () => useMediaQuery(PHONE_QUERY);

export function onPhone(): boolean {
  return window.matchMedia?.(PHONE_QUERY).matches ?? false;
}
