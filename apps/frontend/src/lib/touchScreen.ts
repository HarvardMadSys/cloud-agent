import { useMediaQuery } from './useMediaQuery';

/** A finger is what this device is used with. A laptop with a touch screen has its mouse. */
const TOUCH_QUERY = '(pointer: coarse)';

export const useTouchScreen = () => useMediaQuery(TOUCH_QUERY);

export function onTouchScreen(): boolean {
  return window.matchMedia?.(TOUCH_QUERY).matches ?? false;
}
