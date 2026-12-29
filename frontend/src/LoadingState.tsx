import { CircularProgress } from '@mui/material';

type LoadingVariant = 'screen' | 'page' | 'section' | 'inline' | 'compact';

export function LoadingState({ label = 'Loading…', variant = 'section', className = '' }: {
  label?: string;
  variant?: LoadingVariant;
  className?: string;
}) {
  const classes = ['app-loading', `app-loading-${variant}`, className].filter(Boolean).join(' ');
  if (variant === 'screen') {
    return <div className={`${classes} app-loading-branded-screen`} role="status" aria-live="polite">
      <div className="app-loading-brand-animation" aria-hidden="true">
        <span className="app-loading-orbit app-loading-orbit-one" />
        <span className="app-loading-orbit app-loading-orbit-two" />
        <span className="app-loading-logo-halo" />
        <img className="app-loading-logo" src="/chiefvoice-logo.png" alt="" />
        <span className="app-loading-orbit-dot" />
      </div>
      <div className="app-loading-screen-copy">
        <strong>ChiefVoice</strong>
        <span>{label}</span>
        <div className="app-loading-progress" aria-hidden="true"><span /></div>
      </div>
    </div>;
  }

  const content = <><CircularProgress size={variant === 'page' ? 26 : variant === 'section' ? 22 : 16} />
    {label && <span>{label}</span>}</>;

  if (variant === 'inline' || variant === 'compact') {
    return <span className={classes} role="status" aria-live="polite">{content}</span>;
  }

  return <div className={classes} role="status" aria-live="polite">{content}</div>;
}
