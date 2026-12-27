import { Skeleton } from '@mui/material';

export function TableSkeletonRows({ columns, rows = 6 }: { columns: number; rows?: number }) {
  return <>{Array.from({ length: rows }, (_, row) => <tr className="table-loading-row" key={`loading-row-${row}`} aria-hidden="true">
    {Array.from({ length: columns }, (_, column) => {
      const width = [58, 76, 88, 66, 48][(row + column * 2) % 5];
      return <td key={`loading-cell-${column}`}><Skeleton variant="rounded" height={12} width={`${width}%`} /></td>;
    })}
  </tr>)}</>;
}

export function TableLoadingSkeleton({ columns, rows = 7, label = 'Loading table', className = '' }: {
  columns: number; rows?: number; label?: string; className?: string;
}) {
  return <div className={`table-loading-skeleton ${className}`.trim()} role="status" aria-label={label}>
    <table className="data-table table-loading-placeholder">
      <thead><tr>{Array.from({ length: columns }, (_, index) => <th key={`loading-heading-${index}`}>
        <Skeleton variant="rounded" height={11} width={`${52 + (index % 3) * 12}%`} />
      </th>)}</tr></thead>
      <tbody><TableSkeletonRows columns={columns} rows={rows} /></tbody>
    </table>
  </div>;
}
