import { useState } from 'react';
import { Alert, Avatar, Box, Typography } from '@mui/material';
import LockIcon from '@mui/icons-material/Lock';
import EditIcon from '@mui/icons-material/Edit';
import { useAuth } from '../context/AuthContext';
import { useReadOnly } from '../hooks/useReadOnly';
import { useCanEdit } from '../hooks/useCanEdit';

/**
 * Header bar shown whenever the current view targets another patient's
 * data. Dismissible per patient + access level: closing it hides it for
 * that combination only, and it returns when the supporter switches to a
 * different patient or their role changes.
 */
export function ReadOnlyBanner() {
  const readOnly = useReadOnly();
  const canEdit = useCanEdit();
  const { grants, activePatientId } = useAuth();
  const bannerKey = `${activePatientId ?? ''}:${canEdit ? 'editor' : 'viewer'}`;
  const [dismissedKey, setDismissedKey] = useState<string | null>(null);

  if (!readOnly || dismissedKey === bannerKey) return null;

  const patient = grants.find(g => g.patient_id === activePatientId);
  const name = patient?.name ?? 'another patient';

  return (
    <Alert
      severity={canEdit ? 'info' : 'warning'}
      icon={false}
      onClose={() => setDismissedKey(bannerKey)}
      sx={{
        m: 2,
        mb: 0,
        borderRadius: 2,
        alignItems: 'center',
        '& .MuiAlert-message': { width: '100%', p: 0 },
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
        <Box
          sx={{
            width: 26,
            height: 26,
            borderRadius: 1.5,
            bgcolor: 'rgba(0,0,0,0.15)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            flexShrink: 0,
          }}
        >
          {canEdit
            ? <EditIcon sx={{ fontSize: 15 }} />
            : <LockIcon sx={{ fontSize: 15 }} />}
        </Box>
        <Box sx={{ flex: 1, minWidth: 200 }}>
          <Typography variant="body2" sx={{ fontWeight: 700, lineHeight: 1.3 }}>
            {canEdit
              ? `Editing · ${name}'s records`
              : `Read-only · viewing ${name}'s records`}
          </Typography>
          <Typography variant="caption" sx={{ opacity: 0.85, display: 'block', lineHeight: 1.4 }}>
            {canEdit
              ? `You have editor access — changes you save will be written to ${name}'s dashboard. Keep your login secure and never share your account.`
              : `Keep your login secure and never share your account. You can't edit, upload, or delete ${name}'s data.`}
          </Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Avatar
            src={patient?.picture_url ?? undefined}
            sx={{
              width: 26,
              height: 26,
              bgcolor: canEdit ? 'secondary.main' : 'warning.dark',
              fontSize: '0.75rem',
            }}

>
            {name.charAt(0).toUpperCase()}
          </Avatar>
        </Box>
      </Box>
    </Alert>
  );
}
