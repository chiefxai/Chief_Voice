import { Tooltip } from '@mui/material';

/** Keep long entity names compact in card layouts while exposing the full name on hover/focus. */
export default function TruncatedCardTitle({ children, className = '' }: {
  children: string;
  className?: string;
}) {
  return <Tooltip title={children} arrow placement="top">
    <span className={`truncated-card-title ${className}`.trim()} tabIndex={0}>{children}</span>
  </Tooltip>;
}
