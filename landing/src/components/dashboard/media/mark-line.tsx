import type { Ref } from "react";
import { Button } from "@/components/ui/button";

/**
 * What a person has set on an item that keeps it back, and the one button that
 * takes it off. The caller sends the command, and says while it is awaited.
 */
export function MarkLine({ text, action, label, pending, onAction, button }: {
  text: string;
  action: string;
  /** The button by name for a screen reader, with the item it is about. */
  label: string;
  pending: boolean;
  onAction: () => void;
  /** The button, for a caller that hands it the focus. */
  button?: Ref<HTMLButtonElement>;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <p className="min-w-0 break-words text-sm">{text}</p>
      {/* `aria-disabled`, not `disabled`: a button that becomes disabled loses focus. */}
      <Button ref={button} variant="outline" size="sm" className="shrink-0" aria-label={label} aria-disabled={pending} onClick={onAction}>
        {action}
      </Button>
    </div>
  );
}
