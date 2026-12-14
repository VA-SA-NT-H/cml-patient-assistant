import { Typography } from '@mui/material';
import type { SxProps, Theme } from '@mui/material';

/** Always-on informational-use disclaimer (Dashboard + Chat). */
export const MedicalDisclaimer = ({ sx }: { sx?: SxProps<Theme> }) => (
  <Typography
    variant="caption"
    color="text.secondary"
    sx={{ lineHeight: 1.6, ...sx }}
  >
    This tool provides informational support only and does not replace professional
    medical advice. Always consult your healthcare provider before making changes
    to your treatment.
  </Typography>
);
