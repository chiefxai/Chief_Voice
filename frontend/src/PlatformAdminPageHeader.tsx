import type { ReactNode } from 'react';
import { Typography } from '@mui/material';

export default function PlatformAdminPageHeader({ eyebrow, title, description, actions }: {
  eyebrow: string;
  title: string;
  description: string;
  actions?: ReactNode;
}) {
  return <header className="platform-admin-page-header">
    <div className="platform-admin-page-header-copy">
      <span className="eyebrow">{eyebrow}</span>
      <Typography component="h1">{title}</Typography>
      <Typography variant="body2" color="text.secondary">{description}</Typography>
    </div>
    {actions && <div className="platform-admin-page-actions">{actions}</div>}
  </header>;
}
