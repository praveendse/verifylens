import { Info, X } from 'lucide-react';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';

interface InfoPopoverProps {
  /** Accessible name of the i button, e.g. "About verification modes". */
  label: string;
  /** Heading inside the panel. */
  title: string;
  /** Panel position under the button: centred, or its right edge on the button's (near a card's right edge). */
  align?: 'center' | 'end';
  children: ReactNode;
}

/** Small round i button (styled like the outline buttons) that opens a panel; closes on Escape, outside click or its X. */
export function InfoPopover({ label, title, align = 'center', children }: InfoPopoverProps) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const anchorRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    const onDown = (e: MouseEvent) => {
      if (!anchorRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('mousedown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('mousedown', onDown);
    };
  }, [open]);

  return (
    <div ref={anchorRef} className="mode-info-anchor">
      <button
        type="button"
        className="outline-button info-button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(v => !v)}
      >
        <Info size={15} />
      </button>
      {open && (
        <div
          id={id}
          className={`mode-info${align === 'end' ? ' is-end' : ''}`}
          role="dialog"
          aria-label={title}
        >
          <div className="mode-info-head">
            <strong>{title}</strong>
            <button
              type="button"
              className="mode-info-close"
              aria-label="Close"
              onClick={() => setOpen(false)}
            >
              <X size={15} />
            </button>
          </div>
          {children}
        </div>
      )}
    </div>
  );
}
