import { useState } from 'react';
import { Box, TextField, IconButton, Paper, Typography } from '@mui/material';
import SendIcon from '@mui/icons-material/Send';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import { useTheme } from '../theme/ThemeProvider';
import { useReadOnly } from '../hooks/useReadOnly';
import { useAuth } from '../context/AuthContext';
import { MedicalDisclaimer } from './MedicalDisclaimer';

interface ChatInputProps {
  onSendMessage: (message: string) => void;
  disabled?: boolean;
}

export const ChatInput = ({ onSendMessage, disabled = false }: ChatInputProps) => {
  const [message, setMessage] = useState('');
  const { mode } = useTheme();
  const readOnly = useReadOnly();
  const { grants, activePatientId } = useAuth();
  const viewingName = grants.find(g => g.patient_id === activePatientId)?.name ?? 'another patient';

  const handleSend = () => {
    if (message.trim() && !disabled) {
      onSendMessage(message.trim());
      setMessage('');
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const hasContent = message.trim().length > 0;

  return (
    <Box
      sx={{
        px: 3,
        pb: 1,
        pt: 0.5,
      }}
    >
      {/* C11: framing note when the assistant is answering about another patient's records */}
      {readOnly && (
        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            gap: 0.75,
            mb: 0.75,
            px: 1,
            py: 0.5,
            borderRadius: 1.5,
            bgcolor: 'rgba(232, 87, 58, 0.08)',
          }}
        >
          <InfoOutlinedIcon sx={{ fontSize: 14, color: 'primary.main', flexShrink: 0 }} />
          <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem', lineHeight: 1.4 }}>
            Assistant answers use <strong>{viewingName}'s</strong> records — informational only,
            not a diagnosis or treatment advice.
          </Typography>
        </Box>
      )}
      <Paper
        elevation={0}
        sx={{
          display: 'flex',
          alignItems: 'flex-end',
          p: 0.5,
          borderRadius: 3,
          border: '1.5px solid',
          borderColor: 'divider',
          transition: 'all 0.25s cubic-bezier(0.4, 0, 0.2, 1)',
          bgcolor: 'background.paper',
          '&:focus-within': {
            borderColor: 'primary.main',
            boxShadow: mode === 'dark'
              ? '0 0 0 3px rgba(232, 87, 58, 0.12), 0 4px 16px rgba(232, 87, 58, 0.08)'
              : '0 0 0 3px rgba(232, 87, 58, 0.08), 0 4px 16px rgba(232, 87, 58, 0.05)',
          },
        }}
      >
        <TextField
          fullWidth
          multiline
          maxRows={2}
          placeholder="Ask about CML, medications, side effects..."
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={disabled}
          variant="standard"
          aria-label="Chat message input"
          slotProps={{
            input: {
              disableUnderline: true,
            },
          }}
          sx={{
            '& .MuiInputBase-root': {
              p: 1,
              fontSize: '0.85rem',
            },
            '& .MuiInputBase-input::placeholder': {
              opacity: 0.45,
            },
          }}
        />
        <IconButton
          color="primary"
          onClick={handleSend}
          disabled={!hasContent || disabled}
          aria-label="Send message"
          sx={{
            ml: 0.5,
            width: 36,
            height: 36,
            borderRadius: 2,
            background: hasContent
              ? 'linear-gradient(135deg, #E8573A 0%, #C4432B 100%)'
              : 'transparent',
            color: hasContent ? 'white' : 'text.secondary',
            transition: 'all 0.2s ease-in-out',
            '&:hover': {
              background: hasContent
                ? 'linear-gradient(135deg, #C4432B 0%, #E8573A 100%)'
                : 'transparent',
              transform: hasContent ? 'scale(1.05)' : 'none',
            },
            '&:disabled': {
              background: 'transparent',
              color: 'text.secondary',
            },
          }}
        >
          <SendIcon sx={{ fontSize: 16 }} />
        </IconButton>
      </Paper>
      <Box sx={{ textAlign: 'center', mt: 0.75 }}>
        <MedicalDisclaimer sx={{ opacity: 0.7 }} />
      </Box>
    </Box>
  );
};
