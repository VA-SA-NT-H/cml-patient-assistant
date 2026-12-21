import { useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Box, Typography, Button, Paper, Stack, Alert, CircularProgress } from '@mui/material';
import LocalHospitalIcon from '@mui/icons-material/LocalHospital';
import PeopleOutlineIcon from '@mui/icons-material/PeopleOutline';
import { useAuth } from '../context/AuthContext';
import { apiClient } from '../api';
import { MedicalDisclaimer } from '../components/MedicalDisclaimer';

const OAUTH_ERRORS: Record<string, string> = {
  oauth_failed: 'Google sign-in failed. Please try again.',
  no_user_info: 'Could not retrieve your Google profile. Please try again.',
  email_not_verified: 'Your Google account email must be verified to sign in.',
  missing_identity: 'Google sign-in did not provide an account ID or email.',
  db_error: 'Server error while completing sign-in. Please try again.',
};

export const LoginPage = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { login, isAuthenticated, setToken } = useAuth();
  const exchangedCodeRef = useRef<string | null>(null);
  const [exchanging, setExchanging] = useState(false);
  const [exchangeError, setExchangeError] = useState<string | null>(null);
  const oauthError = searchParams.get('error');
  const errorMessage =
    exchangeError ??
    (oauthError ? (OAUTH_ERRORS[oauthError] ?? 'Sign-in failed. Please try again.') : null);

  useEffect(() => {
    const code = searchParams.get('code');
    if (code) {
      if (exchangedCodeRef.current === code) return;
      exchangedCodeRef.current = code;
      setExchangeError(null);
      setExchanging(true);
      navigate('/login', { replace: true });

      (async () => {
        try {
          const response = await fetch(`${apiClient.getBaseUrl()}/auth/exchange`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ code }),
          });
          if (!response.ok) {
            setExchangeError('Google sign-in could not be completed. Please try again.');
            return;
          }
          const data = await response.json();
          if (data?.access_token) {
            setToken(data.access_token);
          } else {
            setExchangeError('Sign-in response was missing a session token. Please try again.');
          }
        } catch {
          setExchangeError('Could not reach the server to complete sign-in. Please try again.');
        } finally {
          setExchanging(false);
        }
      })();
      return;
    }

    // Legacy transition: still accept ?token= once, then scrub it from history.
    const token = searchParams.get('token');
    if (token) {
      setToken(token);
      navigate('/', { replace: true });
      return;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  useEffect(() => {
    if (isAuthenticated) {
      navigate('/', { replace: true });
    }
  }, [isAuthenticated, navigate]);

  return (
    <Box
      sx={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        bgcolor: 'background.default',
      }}
    >
      <Paper
        elevation={0}
        sx={{
          p: 6,
          maxWidth: 400,
          width: '100%',
          textAlign: 'center',
          border: 1,
          borderColor: 'divider',
        }}
      >
        <Box
          sx={{
            width: 64,
            height: 64,
            borderRadius: '50%',
            background: 'linear-gradient(135deg, #E8573A 0%, #2A9D8F 100%)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            mx: 'auto',
            mb: 3,
          }}
        >
          <LocalHospitalIcon sx={{ fontSize: 32, color: 'white' }} />
        </Box>

        <Typography variant="h4" sx={{ fontWeight: 700, mb: 1 }}>
          CML Assistant
        </Typography>
        <Typography variant="body1" color="text.secondary" sx={{ mb: 4 }}>
          Your personalized CML management companion
        </Typography>

        {errorMessage && (
          <Alert severity="error" sx={{ mb: 3, textAlign: 'left' }}>
            {errorMessage}
          </Alert>
        )}

        <Stack spacing={2}>
          <Button
            variant="contained"
            startIcon={exchanging ? <CircularProgress size={18} color="inherit" /> : <LocalHospitalIcon />}
            onClick={() => login('patient')}
            disabled={exchanging}
            fullWidth
            size="large"
            sx={{
              py: 1.5,
              textTransform: 'none',
              fontSize: '1rem',
            }}
          >
            {exchanging ? 'Completing sign-in...' : 'Continue as patient'}
          </Button>
          <Button
            variant="outlined"
            startIcon={<PeopleOutlineIcon />}
            onClick={() => login('support')}
            disabled={exchanging}
            fullWidth
            size="large"
            sx={{
              py: 1.5,
              textTransform: 'none',
              fontSize: '1rem',
            }}
          >
            Continue as supporter
          </Button>
        </Stack>

        <Typography variant="caption" color="text.secondary" sx={{ mt: 3, display: 'block' }}>
          Patient: track your own labs and treatment.
          <br />
          Supporter: view a patient&apos;s dashboard once they invite you.
        </Typography>

        <Typography variant="caption" color="text.secondary" sx={{ mt: 2, display: 'block' }}>
          Secure authentication powered by Google OAuth
        </Typography>

        <MedicalDisclaimer sx={{ mt: 1.5, display: 'block', opacity: 0.75 }} />
      </Paper>
    </Box>
  );
};
