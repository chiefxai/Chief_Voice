import { CircularProgress } from '@mui/material';

type LoadingVariant = 'screen' | 'page' | 'section' | 'inline' | 'compact';

export function LoadingState({ label = 'Loading…', variant = 'section', className = '' }: {
  label?: string;
  variant?: LoadingVariant;
  className?: string;
}) {
  const classes = ['app-loading', `app-loading-${variant}`, className].filter(Boolean).join(' ');
  const content = <><CircularProgress size={variant === 'screen' || variant === 'page' ? 26 : variant === 'section' ? 22 : 16} />
    {label && <span>{label}</span>}</>;

  if (variant === 'inline' || variant === 'compact') {
    return <span className={classes} role="status" aria-live="polite">{content}</span>;
  }

  return <div className={classes} role="status" aria-live="polite">{content}</div>;
}
