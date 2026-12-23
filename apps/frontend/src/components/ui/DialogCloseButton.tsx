import { IconButton, type IconButtonProps } from './IconButton';
import { DialogCloseIcon } from './icons';

/** The close control in the top right corner of a dialog; `label` is its name. */
export function DialogCloseButton(button: Omit<IconButtonProps, 'children'>) {
  return (
    <IconButton {...button}>
      <DialogCloseIcon />
    </IconButton>
  );
}
