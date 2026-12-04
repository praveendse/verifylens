import { formatUsd } from './format';

describe('formatUsd', () => {
  it('keeps fractions of a cent readable and large sums short', () => {
    expect(formatUsd(0)).toBe('$0.00');
    expect(formatUsd(0.00042)).toBe('$0.00042');
    expect(formatUsd(0.0312)).toBe('$0.031');
    expect(formatUsd(3.1)).toBe('$3.10');
    expect(formatUsd(1234)).toBe('$1.2K');
  });
});
