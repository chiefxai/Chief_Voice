import type { ReactNode } from 'react';
import { Typography } from '@mui/material';

export default function PlatformAdminPageHeader({ title, actions }: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return <header className="platform-admin-page-header">
    <div className="platform-admin-page-header-copy">
      <Typography component="h1">{title}</Typography>
    </div>
    {actions && <div className="platform-admin-page-actions">{actions}</div>}
  </header>;
}
