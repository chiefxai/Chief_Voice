import { Paper, Skeleton } from '@mui/material';

export function ResourceGridSkeleton({ className, label, count = 3 }: {
  className: string;
  label: string;
  count?: number;
}) {
  return <div className={`resource-card-grid resource-grid-skeleton ${className}`} role="status" aria-label={label}>
    {Array.from({ length: count }, (_, index) => <Paper key={index} className="resource-card resource-grid-skeleton-card" elevation={0}>
      <div className="resource-grid-skeleton-heading">
        <Skeleton variant="rounded" width={38} height={38} />
        <div><Skeleton width={index % 2 ? 118 : 148} height={15} /><Skeleton width={92} height={12} /></div>
        <Skeleton className="resource-grid-skeleton-status" variant="rounded" width={56} height={21} />
      </div>
      <div className="resource-grid-skeleton-details">
        <Skeleton variant="rounded" width="100%" height={34} />
        <Skeleton variant="rounded" width="100%" height={34} />
      </div>
      <div className="resource-grid-skeleton-footer"><Skeleton variant="rounded" width="100%" height={33} /><Skeleton variant="circular" width={30} height={30} /></div>
    </Paper>)}
  </div>;
}
