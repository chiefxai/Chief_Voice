import { useCallback, useMemo, useState } from 'react';

export type TableSortDirection = 'asc' | 'desc';
export type TableSort = { id: string; direction: TableSortDirection } | null;

function compareValues(left: unknown, right: unknown): number {
  if (left == null && right == null) return 0;
  if (left == null) return 1;
  if (right == null) return -1;
  const leftValue = left instanceof Date ? left.getTime() : left;
  const rightValue = right instanceof Date ? right.getTime() : right;
  if (typeof leftValue === 'number' && typeof rightValue === 'number') return leftValue - rightValue;
  if (typeof leftValue === 'boolean' && typeof rightValue === 'boolean') return Number(leftValue) - Number(rightValue);
  return String(leftValue).localeCompare(String(rightValue), undefined, { numeric: true, sensitivity: 'base' });
}

export function useTableSort<T>(rows: T[], getValue: (row: T, columnId: string) => unknown) {
  const [sort, setSort] = useState<TableSort>(null);
  const sortedRows = useMemo(() => {
    if (!sort) return rows;
    const multiplier = sort.direction === 'asc' ? 1 : -1;
    return [...rows].sort((left, right) => {
      const leftValue = getValue(left, sort.id);
      const rightValue = getValue(right, sort.id);
      if (leftValue == null || rightValue == null) return leftValue == null ? rightValue == null ? 0 : 1 : -1;
      return compareValues(leftValue, rightValue) * multiplier;
    });
  }, [getValue, rows, sort]);
  const onSort = useCallback((id: string) => setSort(current => current?.id !== id
    ? { id, direction: 'asc' }
    : current.direction === 'asc' ? { id, direction: 'desc' } : null), []);
  return { rows: sortedRows, sort, onSort };
}
