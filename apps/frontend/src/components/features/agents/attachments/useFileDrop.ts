'use client';

import { useState, type DragEvent } from 'react';

/**
 * Files dropped on a composer's box, which spreads `handlers` and takes `className`, its outline
 * while they are over it. A drag of anything else, such as text into the message box, stays the
 * browser's.
 */
export function useFileDrop({
  disabled,
  onDrop,
}: {
  disabled: boolean;
  onDrop: (transfer: DataTransfer) => void;
}) {
  const [over, setOver] = useState(false);
  const holdsFiles = (event: DragEvent) => event.dataTransfer.types.includes('Files');
  return {
    className: over && !disabled ? 'ui-composer-dropping' : '',
    handlers: {
      onDragOver(event: DragEvent) {
        if (!holdsFiles(event)) return;
        // Prevented while disabled too: the browser would open the file in place of the page.
        event.preventDefault();
        if (disabled) event.dataTransfer.dropEffect = 'none';
        setOver(true);
      },
      onDragLeave(event: DragEvent) {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false);
      },
      onDrop(event: DragEvent) {
        setOver(false);
        if (!holdsFiles(event)) return;
        event.preventDefault();
        if (!disabled) onDrop(event.dataTransfer);
      },
    },
  };
}
