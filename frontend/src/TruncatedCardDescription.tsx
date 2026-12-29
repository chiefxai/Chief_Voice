import { Tooltip } from '@mui/material';

/** Keep card copy to a consistent two lines while making the full text available on hover/focus. */
export default function TruncatedCardDescription({ children, className = '' }: {
  children: string;
  className?: string;
}) {
  return <Tooltip title={children} arrow placement="top">
    <span className={`truncated-card-description ${className}`.trim()} tabIndex={0}>{children}</span>
  </Tooltip>;
}
