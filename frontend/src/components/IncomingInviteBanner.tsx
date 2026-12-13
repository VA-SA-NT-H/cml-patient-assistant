import { useEffect, useState } from 'react';
import { Alert, Button, Box } from '@mui/material';
import { apiClient } from '../api';
import { useAuth } from '../context/AuthContext';

interface Pending {
  id: number;
  patient_id: string;
  patient_name: string | null;
  role: string;
  created_at: string;
}

export function IncomingInviteBanner() {
  const { refreshGrants } = useAuth();
  const [pending, setPending] = useState<Pending[]>([]);

  useEffect(() => {
    apiClient.getIncomingInvites()
      .then((rows: Pending[]) => setPending(Array.isArray(rows) ? rows : []))
      .catch(() => setPending([]));
  }, []);

  if (pending.length === 0) return null;

  const act = async (id: number, accept: boolean) => {
    try {
      if (accept) await apiClient.acceptInvite(id);
      else await apiClient.declineInvite(id);
      setPending(p => p.filter(x => x.id !== id));
      await refreshGrants();
    } catch {
      // keep the banner; user can retry
    }
  };

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1, px: 2, pt: 2 }}>
      {pending.map(inv => (
        <Alert
          key={inv.id}
          severity="info"
          action={
            <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
              <Button size="small" color="inherit" onClick={() => act(inv.id, false)}>
                Decline
              </Button>
              <Button size="small" color="inherit" variant="contained" onClick={() => act(inv.id, true)}>
                Accept
              </Button>
            </Box>
          }
        >
          {inv.patient_name ?? 'A patient'} has invited you to view their medical dashboard
          ({inv.role === 'editor' ? 'editor access — you can add and edit their records' : 'read-only'}).
          Keep your login secure and never share your account.
        </Alert>
      ))}
    </Box>
  );
}
