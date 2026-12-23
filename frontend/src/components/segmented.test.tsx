import { render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { touch } from '@/test/render';
import { Segmented } from './segmented';

test('sliding along a segmented control chooses once, on letting go; scrolling chooses nothing', () => {
  const onChange = vi.fn();
  const options = ['day', 'week', 'month'].map((value) => ({ value, label: value }));
  render(<Segmented label="Range" options={options} value="day" onChange={onChange} />);
  const buttons = screen.getAllByRole('button');
  buttons.forEach((button, index) => {
    button.getBoundingClientRect = () => new DOMRect(index * 60, 100, 60, 28);
  });
  const first = buttons[0] as HTMLElement;

  touch(first, 'touchstart', [{ x: 30, y: 110 }]);
  touch(first, 'touchmove', [{ x: 34, y: 160 }]);
  touch(first, 'touchmove', [{ x: 150, y: 160 }]);
  touch(first, 'touchend', [{ x: 150, y: 160 }]);
  expect(onChange).not.toHaveBeenCalled();

  touch(first, 'touchstart', [{ x: 30, y: 110 }]);
  touch(first, 'touchmove', [{ x: 90, y: 110 }]);
  touch(first, 'touchmove', [{ x: 150, y: 110 }]);
  expect(onChange).not.toHaveBeenCalled();
  touch(first, 'touchend', [{ x: 150, y: 110 }]);
  expect(onChange.mock.calls).toEqual([['month']]);
});
