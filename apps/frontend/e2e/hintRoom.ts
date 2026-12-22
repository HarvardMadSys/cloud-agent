import { type Locator } from '@playwright/test';

/** The width an empty search box has left beside its whole hint; below 0, the hint is cut. */
export function hintRoom(search: Locator): Promise<number> {
  return search.evaluate((field: HTMLInputElement) => {
    const style = getComputedStyle(field);
    const context = document.createElement('canvas').getContext('2d')!;
    context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    // The browser keeps the clear button's width free in an empty search box.
    const clear = parseFloat(style.fontSize);
    return (
      field.clientWidth -
      parseFloat(style.paddingLeft) -
      parseFloat(style.paddingRight) -
      clear -
      context.measureText(field.placeholder).width
    );
  });
}
