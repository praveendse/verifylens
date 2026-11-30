import type { ReactNode } from 'react';

/** "Search <span>history.</span>" heading used at the top of every workspace page. */
export function PageHeading({
  title,
  accent,
  actions,
}: {
  title: string;
  accent: string;
  actions?: ReactNode;
}) {
  return (
    <div className="page-top-heading">
      <h1>
        {title} <span>{accent}</span>
      </h1>
      {actions}
    </div>
  );
}
