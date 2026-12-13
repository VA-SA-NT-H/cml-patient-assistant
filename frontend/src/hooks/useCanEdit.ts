import { useAuth } from '../context/AuthContext';

/**
 * True when the current view may be edited:
 * - viewing your own data on a patient login, or
 * - viewing a granted patient's data with an 'editor' grant.
 *
 * Viewer grants and supporter logins looking at their own (empty) account
 * are read-only.
 */
export function useCanEdit(): boolean {
  const { user, intent, grants, activePatientId } = useAuth();
  if (!user) return false;
  const viewingOther = activePatientId !== null && activePatientId !== user.user_id;
  if (!viewingOther) return intent !== 'support';
  return grants.find(g => g.patient_id === activePatientId)?.role === 'editor';
}
