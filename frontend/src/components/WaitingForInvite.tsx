import { useEffect, useState } from 'react';
import { Box, Typography, Paper, Button, Stack, Chip } from '@mui/material';
import PeopleOutlineIcon from '@mui/icons-material/PeopleOutline';
import { apiClient } from '../api';
import { useAuth } from '../context/AuthContext';
import { MedicalDisclaimer } from './MedicalDisclaimer';

interface Pending {
  id: number;
  patient_id: string;
  patient_name: string | null;
  created_at: string;
  role?: string;
}

/**
 * Landing screen for supporter accounts with no active grants yet:
 * explains how access works and lists pending invites to accept.
 */
export function WaitingForInvite() {
  const { refreshGrants } = useAuth();
  const [pending, setPending] = useState<Pending[]>([]);

  useEffect(() => {
    apiClient.getIncomingInvites()
      .then((rows: Pending[]) => setPending(Array.isArray(rows) ? rows : []))
      .catch(() => setPending([]));
  }, []);

  const act = async (id: number, accept: boolean) => {
    try {
      if (accept) await apiClient.acceptInvite(id);
      else await apiClient.declineInvite(id);
      setPending(p => p.filter(x => x.id !== id));
      if (accept) await refreshGrants();
    } catch {
      // keep the row; user can retry
    }
  };

  return (
    <Box
      sx={{
        minHeight: '60vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        px: 2,
      }}
    >
      <Paper
        elevation={0}
        sx={{
          p: 5,
          maxWidth: 520,
          width: '100%',
          border: 1,
          borderColor: 'divider',
        }}
      >
        <Box
          sx={{
            width: 56,
            height: 56,
            borderRadius: '50%',
            bgcolor: 'primary.main',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            mx: 'auto',
            mb: 2,
          }}
        >
          <PeopleOutlineIcon sx={{ fontSize: 28, color: 'white' }} />
        </Box>

        <Typography variant="h5" sx={{ fontWeight: 700, textAlign: 'center', mb: 1 }}>
          You&apos;re signed in as a supporter
        </Typography>
        <Typography variant="body1" color="text.secondary" sx={{ textAlign: 'center', mb: 3 }}>
          You&apos;ll see a patient&apos;s dashboard here once they invite you.
          Ask the patient to share your email address from their Sharing page —
          no one can view your data, and you stay read-only.
        </Typography>

        <Typography variant="subtitle2" sx={{ mb: 1 }}>
          Pending invitations
        </Typography>

        {pending.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No invitations yet. They&apos;ll appear here automatically.
          </Typography>
        ) : (
          <Stack spacing={1.5}>
            {pending.map(inv => (
              <Box
                key={inv.id}
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 1,
                  border: 1,
                  borderColor: 'divider',
                  borderRadius: 1,
                  p: 1.5,
                }}
              >
                <Box sx={{ minWidth: 0 }}>
                  <Typography variant="body2" noWrap>
                    {inv.patient_name ?? 'A patient'}
                  </Typography>
                  <Chip
                    label={inv.role === 'editor' ? 'Can edit records' : 'Read-only access'}
                    size="small" sx={{ mt: 0.5 }}
                  />
                </Box>
                <Stack direction="row" spacing={1}>
                  <Button size="small" onClick={() => act(inv.id, false)}>
                    Decline
                  </Button>
                  <Button size="small" variant="contained" onClick={() => act(inv.id, true)}>
                    Accept
                  </Button>
                </Stack>
              </Box>
            ))}
          </Stack>
        )}
        <Box sx={{ mt: 3 }}>
          <MedicalDisclaimer sx={{ opacity: 0.6 }} />
        </Box>
      </Paper>
    </Box>
  );
}
