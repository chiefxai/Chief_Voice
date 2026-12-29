import { ReactNode, PointerEvent as ReactPointerEvent, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react';
import type { TableSort } from './tableSorting';

export type ResizableTableColumn = {
  id: string;
  label: ReactNode;
  width: number;
  minWidth?: number;
  sortable?: boolean;
};

type DragState = { pointerId: number; index: number; startX: number; startWidths: number[] };

function readWidths(key: string): Record<string, number> {
  try {
    const value = localStorage.getItem(key);
    if (!value) return {};
    const parsed = JSON.parse(value) as Record<string, unknown>;
    const widths: Record<string, number> = {};
    for (const [id, width] of Object.entries(parsed)) {
      if (typeof width === 'number' && Number.isFinite(width) && width > 0) widths[id] = width;
    }
    return widths;
  } catch {
    return {};
  }
}

export function ResizableTable({ id, columns, children, className = '', minWidth, sort, onSort }: {
  id: string;
  columns: ResizableTableColumn[];
  children: ReactNode;
  className?: string;
  minWidth?: number;
  sort?: TableSort;
  onSort?: (id: string) => void;
}) {
  const storageKey = `chiefvoice.table-widths.${id}`;
  const [savedWidths, setSavedWidths] = useState<Record<string, number>>(() => readWidths(storageKey));
  const drag = useRef<DragState | null>(null);
  const widths = useMemo(() => columns.map(column => Math.max(column.minWidth || 56,
    savedWidths[column.id] || column.width)), [columns, savedWidths]);
  const totalWidth = widths.reduce((total, width) => total + width, 0);

  useEffect(() => {
    const timeout = window.setTimeout(() => {
      try { localStorage.setItem(storageKey, JSON.stringify(savedWidths)); }
      catch { /* Column sizing still works for this session when storage is unavailable. */ }
    }, 120);
    return () => window.clearTimeout(timeout);
  }, [savedWidths, storageKey]);

  function resize(index: number, delta: number) {
    setSavedWidths(current => {
      const next = columns.map((column, columnIndex) => Math.max(column.minWidth || 56,
        current[column.id] || column.width));
      if (index < columns.length - 1) {
        const nextIndex = index + 1;
        const minCurrent = columns[index].minWidth || 56;
        const minNext = columns[nextIndex].minWidth || 56;
        const boundedDelta = Math.max(minCurrent - next[index], Math.min(next[nextIndex] - minNext, delta));
        next[index] += boundedDelta;
        next[nextIndex] -= boundedDelta;
      } else {
        next[index] = Math.max(columns[index].minWidth || 56, Math.min(1200, next[index] + delta));
      }
      return Object.fromEntries(columns.map((column, columnIndex) => [column.id, next[columnIndex]]));
    });
  }

  function onPointerDown(event: ReactPointerEvent<HTMLSpanElement>, index: number) {
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointerId: event.pointerId, index, startX: event.clientX, startWidths: [...widths] };
  }

  function onPointerMove(event: ReactPointerEvent<HTMLSpanElement>) {
    const active = drag.current;
    if (!active || active.pointerId !== event.pointerId) return;
    const delta = event.clientX - active.startX;
    setSavedWidths(() => {
      const next = [...active.startWidths];
      const index = active.index;
      if (index < columns.length - 1) {
        const nextIndex = index + 1;
        const minCurrent = columns[index].minWidth || 56;
        const minNext = columns[nextIndex].minWidth || 56;
        const boundedDelta = Math.max(minCurrent - next[index], Math.min(next[nextIndex] - minNext, delta));
        next[index] = active.startWidths[index] + boundedDelta;
        next[nextIndex] = active.startWidths[nextIndex] - boundedDelta;
      } else {
        next[index] = Math.max(columns[index].minWidth || 56, Math.min(1200, active.startWidths[index] + delta));
      }
      return Object.fromEntries(columns.map((column, columnIndex) => [column.id, next[columnIndex]]));
    });
  }

  return <table className={`data-table resizable-data-table ${className}`.trim()}
    style={{ width: `max(100%, ${Math.max(minWidth || 0, totalWidth)}px)`, minWidth }}>
    <colgroup>{columns.map((column, index) => <col key={column.id} style={{ width: `${widths[index]}px` }} />)}</colgroup>
    <thead><tr>{columns.map((column, index) => <th key={column.id} scope="col"
      aria-sort={sort?.id === column.id ? sort.direction === 'asc' ? 'ascending' : 'descending' : 'none'}>
      {onSort && column.sortable !== false ? <button type="button" className="resizable-table-sort"
        aria-label={`Sort by ${typeof column.label === 'string' ? column.label : column.id}${sort?.id === column.id ? `, currently ${sort.direction === 'asc' ? 'ascending' : 'descending'}` : ''}`}
        onClick={() => onSort(column.id)}>
        <span className="resizable-table-heading">{column.label}</span>
        {sort?.id === column.id ? sort.direction === 'asc' ? <ArrowUp size={13} aria-hidden="true" />
          : <ArrowDown size={13} aria-hidden="true" /> : <ArrowUpDown size={13} aria-hidden="true" />}
      </button> : <span className="resizable-table-heading">{column.label}</span>}
      <span className="resizable-column-handle" role="separator" aria-orientation="vertical" tabIndex={0}
        aria-label={`Resize ${column.id} column`} aria-valuemin={column.minWidth || 56} aria-valuenow={widths[index]}
        title="Drag to resize column; use arrow keys when focused"
        onPointerDown={event => onPointerDown(event, index)} onPointerMove={onPointerMove}
        onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}
        onLostPointerCapture={() => { drag.current = null; }}
        onKeyDown={event => {
          if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
            event.preventDefault(); resize(index, event.key === 'ArrowRight' ? 16 : -16);
          }
        }} />
    </th>)}</tr></thead>
    {children}
  </table>;
}
