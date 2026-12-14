import { useEffect, useState } from 'react';
import {
  Box,
  Typography,
  Paper,
  TextField,
  Button,
  Alert,
  Chip,
  Divider,
  List,
  ListItem,
  ListItemText,
  ListItemSecondaryAction,
  IconButton,
  CircularProgress,
  Avatar,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  MenuItem,
} from '@mui/material';
import { MedicalDisclaimer } from '../components/MedicalDisclaimer';
import DeleteIcon from '@mui/icons-material/Delete';
import ShareIcon from '@mui/icons-material/Share';
import GroupIcon from '@mui/icons-material/Group';
import PersonAddAltIcon from '@mui/icons-material/PersonAddAlt';
import { apiClient } from '../api';
import { useAuth } from '../context/AuthContext';

interface Activity {
  grant_id: number;
  patient_id: string;
  caregiver_email: string;
  caregiver_name: string | null;
  status: string;
  role: string;
  last_viewed_at: string | null;
  last_chated_at: string | null;
}

interface Incoming {
  id: number;
  patient_id: string;
  patient_name: string | null;
  role: string;
  created_at: string;
}

function formatWhen(value: string | null): string {
  if (!value) return 'never';
  const diff = Date.now() - new Date(value).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

function statusChip(status: string) {
  if (status === 'accepted') return { color: 'success' as const, label: 'Active' };
  if (status === 'pending') return { color: 'warning' as const, label: 'Pending' };
  return { color: 'default' as const, label: 'Revoked' };
}

export function Sharing() {
  const { refreshGrants } = useAuth();
  const [activity, setActivity] = useState<Activity[]>([]);
  const [incoming, setIncoming] = useState<Incoming[]>([]);
  const [email, setEmail] = useState('');
  const [inviteRole, setInviteRole] = useState<'viewer' | 'editor'>('viewer');
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const [revoking, setRevoking] = useState<Activity | null>(null);
  const [revokingBusy, setRevokingBusy] = useState(false);
  const [roleBusy, setRoleBusy] = useState<number | null>(null);

  const load = async () => {
    try {
      const [act, inc] = await Promise.all([
        apiClient.getAccessActivity(),
        apiClient.getIncomingInvites(),
      ]);
      setActivity(Array.isArray(act) ? act : []);
      setIncoming(Array.isArray(inc) ? inc : []);
    } catch {
      setNotice({ kind: 'error', text: 'Failed to load sharing data.' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim()) return;
    setSubmitting(true);
    setNotice(null);
    try {
      const response = await apiClient.inviteCaregiver(email.trim(), inviteRole);
      if (response.ok) {
        setNotice({
          kind: 'success',
          text: `Invite sent to ${email.trim().toLowerCase()} as ${inviteRole === 'editor' ? 'an editor' : 'a viewer'}. They'll see it after signing in with Google.`,
        });
        setEmail('');
        setInviteRole('viewer');
        await load();
      } else if (response.status === 409) {
        setNotice({ kind: 'error', text: 'That email already has a pending or active invite.' });
      } else if (response.status === 400) {
        setNotice({ kind: 'error', text: 'Invalid email — you cannot invite your own address.' });
      } else {
        setNotice({ kind: 'error', text: 'Failed to send invite.' });
      }
    } catch {
      setNotice({ kind: 'error', text: 'Failed to send invite.' });
    } finally {
      setSubmitting(false);
    }
  };

  const handleRevoke = async () => {
    if (!revoking) return;
    setRevokingBusy(true);
    setNotice(null);
    try {
      const response = await apiClient.deleteInvite(revoking.grant_id);
      if (response.ok) {
        setNotice({ kind: 'success', text: 'Access revoked.' });
        setRevoking(null);
        await load();
        await refreshGrants();
      } else {
        setNotice({ kind: 'error', text: 'Failed to revoke access.' });
      }
    } catch {
      setNotice({ kind: 'error', text: 'Failed to revoke access.' });
    } finally {
      setRevokingBusy(false);
    }
  };

  const handleRoleChange = async (row: Activity, role: 'viewer' | 'editor') => {
    if (row.role === role) return;
    setRoleBusy(row.grant_id);
    setNotice(null);
    try {
      const response = await apiClient.updateInviteRole(row.grant_id, role);
      if (response.ok) {
        setNotice({
          kind: 'success',
          text: `${row.caregiver_name ?? row.caregiver_email} is now a ${role}.`,
        });
        await load();
        await refreshGrants();
      } else {
        setNotice({ kind: 'error', text: 'Failed to update access role.' });
      }
    } catch {
      setNotice({ kind: 'error', text: 'Failed to update access role.' });
    } finally {
      setRoleBusy(null);
    }
  };

  const handleIncoming = async (id: number, accept: boolean) => {
    setNotice(null);
    try {
      const response = accept ? await apiClient.acceptInvite(id) : await apiClient.declineInvite(id);
      if (response.ok) {
        setNotice({
          kind: 'success',
          text: accept ? 'Invitation accepted — you can now view their dashboard.' : 'Invitation declined.',
        });
        await load();
        await refreshGrants();
      } else {
        setNotice({ kind: 'error', text: 'Failed to respond to invite.' });
      }
    } catch {
      setNotice({ kind: 'error', text: 'Failed to respond to invite.' });
    }
  };

  return (
    <Box sx={{ flex: 1, overflow: 'auto', p: { xs: 2, sm: 4 } }}>
      {/* B4: branded header */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 0.5 }}>
        <Box
          sx={{
            width: 40,
            height: 40,
            borderRadius: 2,
            background: 'linear-gradient(135deg, #E8573A 0%, #C4432B 100%)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            boxShadow: '0 2px 8px rgba(232, 87, 58, 0.3)',
          }}
        >
          <ShareIcon sx={{ color: 'white', fontSize: 20 }} />
        </Box>
        <Typography
          variant="h5"
          sx={{ fontFamily: '"Space Grotesk", sans-serif', fontWeight: 700 }}
        >
          Sharing
        </Typography>
      </Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
        Give a caretaker access to your dashboard and let them ask the assistant about your
        data. Choose <strong>viewer</strong> for read-only access or <strong>editor</strong> if
        they should also be able to add and edit your records — you can change this or revoke
        access anytime.
      </Typography>

      {notice && (
        <Alert severity={notice.kind} sx={{ mb: 2 }} onClose={() => setNotice(null)}>
          {notice.text}
        </Alert>
      )}

      {/* Incoming invites (user is also a caregiver) */}
      {incoming.length > 0 && (
        <Paper sx={{ borderRadius: 3, p: 3, mb: 3 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1 }}>
            <PersonAddAltIcon sx={{ fontSize: 18, color: 'primary.main' }} />
            <Typography variant="h6" sx={{ fontSize: '1rem', fontWeight: 600 }}>
              Invitations for you
            </Typography>
          </Box>
          <List>
            {incoming.map(inv => (
              <ListItem key={inv.id} divider>
                <ListItemText
                  primary={`${inv.patient_name ?? 'A patient'} has invited you to view their medical dashboard`}
                  secondary={
                    inv.role === 'editor'
                      ? 'Editor access — you can add and edit their records. Keep your login secure and never share your account.'
                      : 'Read-only access. Keep your login secure and never share your account.'
                  }
                />
                <ListItemSecondaryAction>
                  <Box sx={{ display: 'flex', gap: 1 }}>
                    <Button size="small" onClick={() => handleIncoming(inv.id, false)}>
                      Decline
                    </Button>
                    <Button size="small" variant="contained" onClick={() => handleIncoming(inv.id, true)}>
                      Accept
                    </Button>
                  </Box>
                </ListItemSecondaryAction>
              </ListItem>
            ))}
          </List>
        </Paper>
      )}

      {/* Invite form */}
      <Paper sx={{ borderRadius: 3, p: 3, mb: 3 }}>
        <Typography variant="h6" sx={{ fontSize: '1rem', fontWeight: 600, mb: 1.5 }}>
          Invite a caretaker
        </Typography>
        <Box component="form" onSubmit={handleInvite} sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap', alignItems: 'flex-start' }}>
          <TextField
            type="email"
            size="small"
            label="Caretaker's Google email"
            placeholder="abc@gmail.com"
            value={email}
            onChange={e => setEmail(e.target.value)}
            helperText="They must sign in with Google using this exact email address."
            sx={{ flex: 1, minWidth: 240 }}
          />
          <TextField
            select
            size="small"
            label="Access level"
            value={inviteRole}
            onChange={e => setInviteRole(e.target.value as 'viewer' | 'editor')}
            sx={{ width: 150 }}
          >
            <MenuItem value="viewer">Viewer</MenuItem>
            <MenuItem value="editor">Editor</MenuItem>
          </TextField>
          <Button type="submit" variant="contained" disabled={submitting || !email.trim()}>
            {submitting ? <CircularProgress size={18} /> : 'Send invite'}
          </Button>
        </Box>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1.5 }}>
          <strong>Viewer</strong> can only read the dashboard. <strong>Editor</strong> can also
          add, edit, and delete records.
        </Typography>
      </Paper>

      {/* People with access */}
      <Paper sx={{ borderRadius: 3, p: 3 }}>
        <Typography variant="h6" sx={{ fontSize: '1rem', fontWeight: 600, mb: 1 }}>
          People with access
        </Typography>
        {loading ? (
          <Box sx={{ py: 3, display: 'flex', justifyContent: 'center' }}>
            <CircularProgress size={24} />
          </Box>
        ) : activity.length === 0 ? (
          /* B8: icon empty state */
          <Box sx={{ py: 3, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1 }}>
            <GroupIcon sx={{ fontSize: 36, color: 'text.secondary', opacity: 0.35 }} />
            <Typography variant="body2" color="text.secondary">
              No one has access yet. Invite a caretaker above.
            </Typography>
          </Box>
        ) : (
          <>
            <Divider sx={{ mb: 1 }} />
            <List>
              {activity.map(row => {
                const chip = statusChip(row.status);
                const displayName = row.caregiver_name ?? row.caregiver_email;
                return (
                  <ListItem key={row.grant_id} divider>
                    {/* B6: initials avatar + colored status chip */}
                    <Avatar sx={{ width: 32, height: 32, mr: 1.5, bgcolor: 'primary.main', fontSize: '0.8rem' }}>
                      {displayName.charAt(0).toUpperCase()}
                    </Avatar>
                    <ListItemText
                      sx={{ pr: 15 }}
                      primary={
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                          <Typography variant="body2" sx={{ fontWeight: 600 }}>
                            {displayName}
                          </Typography>
                          <Chip size="small" color={chip.color} label={chip.label} />
                          <Chip
                            size="small"
                            variant="outlined"
                            label={row.role === 'editor' ? 'Editor' : 'Viewer'}
                          />
                        </Box>
                      }
                      secondary={
                        <>
                          {row.caregiver_name && `${row.caregiver_email} · `}
                          Last viewed: {formatWhen(row.last_viewed_at)} · Last chatted: {formatWhen(row.last_chated_at)}
                        </>
                      }
                    />
                    <ListItemSecondaryAction>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                        {/* Edit the grant's access role (viewer <-> editor) */}
                        <TextField
                          select
                          size="small"
                          label="Access"
                          value={row.role === 'editor' ? 'editor' : 'viewer'}
                          onChange={e => handleRoleChange(row, e.target.value as 'viewer' | 'editor')}
                          disabled={roleBusy === row.grant_id}
                          sx={{ width: 116 }}
                          slotProps={{
                            input: { sx: { fontSize: '0.78rem' } },
                          }}
                        >
                          <MenuItem value="viewer">Viewer</MenuItem>
                          <MenuItem value="editor">Editor</MenuItem>
                        </TextField>
                        {/* B7: confirm before revoking */}
                        <IconButton
                          edge="end"
                          aria-label="Revoke access"
                          onClick={() => setRevoking(row)}
                          color="error"
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </Box>
                    </ListItemSecondaryAction>
                  </ListItem>
                );
              })}
            </List>
          </>
        )}
      </Paper>

      <Box sx={{ mt: 3 }}>
        <MedicalDisclaimer sx={{ opacity: 0.6 }} />
      </Box>

      {/* B7: revoke confirmation — no more one-click access deletion */}
      <Dialog
        open={revoking !== null}
        onClose={() => !revokingBusy && setRevoking(null)}
        PaperProps={{ sx: { borderRadius: 3, minWidth: { xs: 'auto', sm: 380 }, mx: { xs: 2, sm: 0 } } }}
      >
        <DialogTitle sx={{ fontFamily: '"Space Grotesk", sans-serif', fontWeight: 600 }}>
          Revoke access?
        </DialogTitle>
        <DialogContent>
          <Typography color="text.secondary" variant="body2">
            <strong>{revoking?.caregiver_name ?? revoking?.caregiver_email}</strong> will
            immediately lose access to your dashboard and records. Their in-progress chats will
            stop receiving your data. You can invite them again later.
          </Typography>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2.5 }}>
          <Button onClick={() => setRevoking(null)} color="inherit" disabled={revokingBusy}>
            Cancel
          </Button>
          <Button onClick={handleRevoke} color="error" variant="contained" disabled={revokingBusy}>
            {revokingBusy ? <CircularProgress size={16} sx={{ mr: 1, color: 'white' }} /> : null}
            {revokingBusy ? 'Revoking…' : 'Revoke access'}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
