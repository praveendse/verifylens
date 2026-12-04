import { ChevronLeft, ChevronRight } from 'lucide-react';
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';

/**
 * The "At a glance" card. Wide: the stats side by side. Narrow (CSS container
 * query on the card, admin-overview.css): one stat at a time, swipeable with
 * snap points, plus round previous/next buttons and position dots.
 * `labels` names each child, in order, for the buttons and screen readers.
 */
export function GlanceCarousel({ labels, children }: { labels: string[]; children: ReactNode }) {
  const scrollerId = useId();
  const ref = useRef<HTMLDivElement>(null);
  const [index, setIndex] = useState(0);
  // Only a scrolling (narrow) card is a tab stop, so it can be scrolled with the arrow keys.
  const [scrollable, setScrollable] = useState(false);
  const last = labels.length - 1;

  const sync = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const width = el.clientWidth;
    setScrollable(el.scrollWidth > width + 1);
    setIndex(width ? Math.min(last, Math.max(0, Math.round(el.scrollLeft / width))) : 0);
  }, [last]);

  useEffect(() => {
    sync();
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(sync);
    observer.observe(el);
    return () => observer.disconnect();
  }, [sync]);

  function go(target: number) {
    const el = ref.current;
    if (!el) return;
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    el.scrollTo?.({ left: target * el.clientWidth, behavior: reduce ? 'auto' : 'smooth' });
  }

  return (
    <div className="ov-glance">
      <div
        id={scrollerId}
        ref={ref}
        className="ov-glance-stats"
        onScroll={sync}
        tabIndex={scrollable ? 0 : undefined}
        aria-label={scrollable ? 'At a glance: swipe or use the buttons to see each statistic' : undefined}
        role={scrollable ? 'region' : undefined}
      >
        {children}
      </div>
      {/* Hidden by CSS unless the card is narrow. */}
      <div className="ov-glance-nav">
        <button
          type="button"
          aria-controls={scrollerId}
          aria-label={index > 0 ? `Previous: ${labels[index - 1]}` : 'Previous'}
          disabled={index === 0}
          onClick={() => go(index - 1)}
        >
          <ChevronLeft size={18} aria-hidden="true" />
        </button>
        <span className="ov-glance-dots" aria-hidden="true">
          {labels.map((label, i) => (
            <span key={label} className={i === index ? 'is-active' : ''} />
          ))}
        </span>
        <span className="sr-only" aria-live="polite">
          {labels[index]}, {index + 1} of {labels.length}
        </span>
        <button
          type="button"
          aria-controls={scrollerId}
          aria-label={index < last ? `Next: ${labels[index + 1]}` : 'Next'}
          disabled={index === last}
          onClick={() => go(index + 1)}
        >
          <ChevronRight size={18} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}
