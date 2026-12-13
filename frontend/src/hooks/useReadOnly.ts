import { useAuth } from '../context/AuthContext';

/**
 * True when the current view targets another patient's data
 * (caregiver read-only mode), false when viewing own data.
 */
export function useReadOnly(): boolean {
  const { user, activePatientId } = useAuth();
  if (!user || activePatientId === null) return false;
  return activePatientId !== user.user_id;
}
