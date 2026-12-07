import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MarkdownReport from './MarkdownReport';

const table = (n: number) =>
  [
    '| Field | Value |',
    '|---|---|',
    ...Array.from({ length: n }, (_, i) => `| f${i + 1} | v${i + 1} |`),
  ].join('\n');

describe('MarkdownReport tables', () => {
  it('shows no toggle for 10 rows or fewer', () => {
    render(<MarkdownReport markdown={table(10)} />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('collapses tables over 10 rows and expands on click', async () => {
    render(<MarkdownReport markdown={table(14)} />);
    const toggle = screen.getByRole('button', { name: 'Show 4 more' });
    expect(screen.getByRole('table')).toHaveClass('is-collapsed');
    await userEvent.click(toggle);
    expect(screen.getByRole('table')).not.toHaveClass('is-collapsed');
    expect(toggle).toHaveTextContent('Show less');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
  });
});
