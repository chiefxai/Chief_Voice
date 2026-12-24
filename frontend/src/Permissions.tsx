import { createContext, ReactNode, useContext } from 'react';
import type { WorkspaceRole } from './api';

type Permissions = { role: WorkspaceRole; canWrite: boolean; canManageMembers: boolean };
const Context = createContext<Permissions>({ role: 'viewer', canWrite: false, canManageMembers: false });

export function PermissionsProvider({ role, children }: { role: WorkspaceRole; children: ReactNode }) {
  return <Context.Provider value={{ role, canWrite: role !== 'viewer', canManageMembers: role === 'owner' || role === 'admin' }}>
    {children}
  </Context.Provider>;
}

export function usePermissions() { return useContext(Context); }
