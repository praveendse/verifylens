import { useState, type ComponentPropsWithoutRef } from 'react';
import ReactMarkdown, { type ExtraProps } from 'react-markdown';
import remarkGfm from 'remark-gfm';

/** Tables with more body rows than this start collapsed behind "Show more". */
export const TABLE_ROW_LIMIT = 10;

function countBodyRows(node: ExtraProps['node']): number {
  const tbody = node?.children.find(c => c.type === 'element' && c.tagName === 'tbody');
  if (!tbody || tbody.type !== 'element') return 0;
  return tbody.children.filter(c => c.type === 'element' && c.tagName === 'tr').length;
}

/** Rounded, scrollable table box; long tables (e.g. a big infobox) collapse to the first rows. */
function ReportTable({ node, ...props }: ComponentPropsWithoutRef<'table'> & ExtraProps) {
  const rows = countBodyRows(node);
  const [expanded, setExpanded] = useState(false);
  const collapsible = rows > TABLE_ROW_LIMIT;
  return (
    <div className="report-table">
      <div className="report-table-scroll">
        <table {...props} className={collapsible && !expanded ? 'is-collapsed' : undefined} />
      </div>
      {collapsible && (
        <button
          type="button"
          className="report-table-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded(v => !v)}
        >
          {expanded ? 'Show less' : `Show ${rows - TABLE_ROW_LIMIT} more`}
        </button>
      )}
    </div>
  );
}

/**
 * Loaded lazily (see ResultView): the Markdown parser is the biggest library in
 * the app, and nobody needs it until a report is on screen.
 * react-markdown renders React elements, never raw HTML: report text can't inject scripts.
 */
export default function MarkdownReport({ markdown }: { markdown: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ table: ReportTable }}>
      {markdown}
    </ReactMarkdown>
  );
}
