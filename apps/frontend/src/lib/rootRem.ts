/** The root font size in px, which the reader's browser setting changes. */
export const rootRem = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
